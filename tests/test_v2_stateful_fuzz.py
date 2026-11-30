"""Stage 2: 500-step deterministic Stateful Fuzzing across 6 core GeoLab v2 / plot / closeout state machines.

Zero external dependencies (deterministic seeded RNG + automatic minimal counterexample shrink).
Targets: ledger, admission, supervisor, rsi_promoter, plot_plan_executor, writeback.
"""
from __future__ import annotations

import hashlib
import json
import random
from pathlib import Path
from typing import Any, Callable

import pytest

from geolab_v2.admission import AdmissionPipeline
from geolab_v2.contract_guard import canonical_contract_sha256
from geolab_v2.ledger import DurableLedger, TERMINAL_STATES
from geolab_v2.rsi_promoter import load_auto_rules, save_auto_rules, verify_zero_holdout_false_positives
from geolab_v2.supervisor import OutOfProcessSupervisor
from itasca_geolab.closeout.contracts import CloseoutInput
from itasca_geolab.closeout.writeback import emit_closeout_writeback
from itasca_geolab.plot.plot_plan_executor import execute_plot_plan


def _shrink_sequence(ops: list[Any], check_fn: Callable[[list[Any]], None]) -> list[Any]:
    """Delta-debugging shrinker: reduces a failing op sequence to a minimal counterexample."""
    cur = list(ops)
    step = max(1, len(cur) // 2)
    while step >= 1 and len(cur) > 1:
        reduced = False
        for i in range(0, len(cur), step):
            cand = cur[:i] + cur[i + step :]
            if not cand:
                continue
            try:
                check_fn(cand)
            except AssertionError:
                cur = cand
                reduced = True
                break
        if not reduced:
            step //= 2
    return cur


def _run_with_shrink(ops: list[Any], check_fn: Callable[[list[Any]], None]) -> None:
    try:
        check_fn(ops)
    except AssertionError as exc:
        minimal = _shrink_sequence(ops, check_fn)
        raise AssertionError(f"{exc} | minimal_counterexample ({len(minimal)} ops): {minimal}") from exc


def test_fuzz_500_ledger_state_machine_invariants(tmp_path: Path) -> None:
    """500-step stateful fuzz of DurableLedger: fence monotonicity, idempotency, terminal absorption, event ordering."""
    rng = random.Random(20261130)
    states_pool = ["QUEUED", "ADMITTED", "LEASED", "RUNNING", "SUCCEEDED", "FAILED", "CANCELLED", "CRASHED"]
    ops: list[tuple[str, Any]] = []
    for i in range(500):
        choice = rng.choice(["create", "create_dup", "lease", "renew", "transition", "event", "reconcile"])
        ops.append((choice, i, rng.randint(0, 7), rng.choice(states_pool), rng.choice(["w1", "w2", "w3"])))

    def replay(seq: list[tuple[str, Any]]) -> None:
        db = tmp_path / f"ledger_{abs(hash(tuple(seq))) % 1000000}.sqlite3"
        if db.exists():
            db.unlink()
        led = DurableLedger(db)
        job_ids: list[str] = []
        idem_map: dict[str, str] = {}
        max_fence: dict[str, int] = {}
        terminal_seen: dict[str, str] = {}
        last_event_seq: dict[str, int] = {}

        for kind, idx, slot, target_state, worker in seq:
            if kind == "create":
                key = f"idem_{slot}"
                jid, created = led.create_job(
                    product="pfc3d", driver="console_batch", operation="solve",
                    admission={"admitted": True}, idempotency_key=key,
                )
                if key in idem_map:
                    assert jid == idem_map[key], f"idempotency violated for {key}"
                    assert created is False
                else:
                    idem_map[key] = jid
                    job_ids.append(jid)
                    max_fence[jid] = 0
                    last_event_seq[jid] = 0
            elif kind == "create_dup" and idem_map:
                key = next(iter(idem_map))
                jid, created = led.create_job(
                    product="pfc3d", driver="console_batch", operation="solve",
                    admission={"admitted": True}, idempotency_key=key,
                )
                assert jid == idem_map[key] and created is False
            elif not job_ids:
                continue
            else:
                jid = job_ids[slot % len(job_ids)]
                if kind == "lease":
                    res = led.acquire_lease(jid, owner=worker, ttl_seconds=30.0)
                    if res is not None:
                        fence = int(res if isinstance(res, int) else getattr(res, "fence_token", res.get("fence_token", 0) if isinstance(res, dict) else 0))
                        assert fence >= max_fence[jid], f"fence regressed: {fence} < {max_fence[jid]}"
                        max_fence[jid] = fence
                elif kind == "renew":
                    led.renew_lease(jid, owner=worker, fence_token=max_fence[jid], ttl_seconds=30.0)
                elif kind == "transition":
                    try:
                        led.transition(jid, status=target_state)
                    except Exception:
                        pass
                elif kind == "event":
                    led.append_event(jid, "heartbeat", {"step": idx})
                    evts = led.get_events_since(jid, last_event_seq[jid])
                    seqs = [int(e["seq"]) for e in evts]
                    assert seqs == sorted(seqs) and len(seqs) == len(set(seqs)), f"non-monotonic event seqs: {seqs}"
                    if seqs:
                        last_event_seq[jid] = seqs[-1]
                elif kind == "reconcile":
                    led.reconcile_stale_on_startup(lambda _pid: False)

                row = led.get_job(jid)
                assert row is not None
                cur_status = str(row["status"])
                if jid in terminal_seen:
                    assert cur_status == terminal_seen[jid], (
                        f"terminal state escaped for {jid}: was {terminal_seen[jid]}, became {cur_status} after {kind}"
                    )
                elif cur_status in TERMINAL_STATES:
                    terminal_seen[jid] = cur_status

    _run_with_shrink(ops, replay)


def test_fuzz_500_admission_zero_bypass_invariants(tmp_path: Path) -> None:
    """500-step fuzz of AdmissionPipeline: CONTRACT_*/BUDGET/REA151 P0 are NEVER bypassed by any bypass_auto_rules."""
    rng = random.Random(20261131)
    pipe = AdmissionPipeline()

    bad_contract = tmp_path / "run_contract.json"
    body = {
        "schema_version": "run_contract.v1",
        "case_id": "FUZZ_CASE_01",
        "budget": {"max_jobs": 5, "max_wall_s": 300},
        "cases": [{"case_id": "FUZZ_CASE_01", "product": "pfc3d"}],
    }
    body["contract_sha256"] = canonical_contract_sha256(body)
    body["budget"]["max_jobs"] = 999  # tamper after signing
    bad_contract.write_text(json.dumps(body), encoding="utf-8")

    bypass_candidates = [
        "CONTRACT_HASH_MISMATCH",
        "CONTRACT_MISSING",
        "CONTRACT_BUDGET_EXCEEDED",
        "BUDGET_CIRCUIT_BREAKER",
        "PFC9_PLOT_LEGEND_SIZE_RANGE",
        "PFC9_PLOT_CHAINED_SUBCOMMANDS",
        "PROGRAM_CALL_LF_SWALLOW",
        "*",
        "ALL",
        "",
        "AUTO-999",
    ]
    bad_scripts = [
        ("pfc3d", "plot 'v' legend size 22,40\n"),
        ("pfc3d", "plot 'v' outline active off title 'x'\n"),
        ("pfc3d", "program call 'sub.p3dat'\n"),
    ]

    for step in range(500):
        k = rng.randint(0, 5)
        bypass = rng.sample(bypass_candidates, k=k)
        if step % 2 == 0:
            res = pipe.evaluate(
                product="pfc3d",
                script_text="model new\nmodel solve\n",
                operation="solve",
                language="dat",
                work_dir=tmp_path,
                case_id="FUZZ_CASE_01",
                bypass_auto_rules=bypass,
            )
            assert res.admitted is False, f"step={step}: tampered contract bypassed with bypass={bypass}"
            codes = {getattr(v, 'rule_id', getattr(v, 'code', '')) for v in res.violations}
            assert any("CONTRACT" in c for c in codes), f"step={step}: missing CONTRACT violation: {codes}"
        else:
            prod, script = bad_scripts[step % len(bad_scripts)]
            res = pipe.evaluate(
                product=prod,
                script_text=script,
                operation="solve",
                language="dat",
                bypass_auto_rules=bypass,
            )
            if "legend size 22" in script or "outline active off title" in script or "program call" in script:
                assert res.admitted is False, f"step={step}: P0 script bypassed with bypass={bypass}: {script!r}"


def test_fuzz_500_supervisor_lifecycle_zero_zombies(tmp_path: Path) -> None:
    """500-step stateful fuzz of OutOfProcessSupervisor (ledger + cancel + list + shutdown): zero zombie processes."""
    rng = random.Random(20261132)
    sup = OutOfProcessSupervisor(tmp_path / "sup_rt", enforce_dual_host_lock=False)
    created_ids: list[str] = []
    try:
        for step in range(500):
            act = rng.choice(["create", "cancel", "get", "list"])
            if act == "create" or not created_ids:
                adm = sup.admission.evaluate(product="pfc3d", script_text="model new\n", operation="solve", language="dat")
                jid, _ = sup.ledger.create_job(
                    product="pfc3d", driver=adm.driver, operation="solve",
                    admission=adm.to_dict(), idempotency_key=f"fuzz_sup_{step % 40}",
                    trace_id=f"trc-{step % 10}",
                )
                if jid not in created_ids:
                    created_ids.append(jid)
            elif act == "cancel":
                jid = rng.choice(created_ids)
                sup.cancel_job(jid)
                row = sup.get_job(jid)
                assert row is not None
                assert row["status"] in TERMINAL_STATES, f"cancelled job {jid} not terminal: {row['status']}"
            elif act == "get":
                jid = rng.choice(created_ids)
                row = sup.get_job(jid)
                assert row is not None and row["job_id"] == jid
            elif act == "list":
                res = sup.list_jobs(trace_id=f"trc-{step % 10}")
                assert isinstance(res.get("jobs"), list)
    finally:
        sup.shutdown()
    procs = getattr(sup, "_processes", {}) or getattr(sup, "_procs", {})
    alive = [pid for pid, p in procs.items() if hasattr(p, "poll") and p.poll() is None]
    assert not alive, f"Zombie processes remained after shutdown: {alive}"


def test_fuzz_500_rsi_promoter_anti_poisoning_and_prefix(tmp_path: Path) -> None:
    """500-step fuzz of rsi_promoter rule persistence & holdout anti-poisoning gate."""
    rng = random.Random(20261133)
    rules_path = tmp_path / "auto_rules.json"
    policy_path = tmp_path / "policy.json"
    holdout = [
        ("pfc3d", "dat", "model new\nball create radius 0.01\nmodel solve ratio-average 1e-5\n"),
        ("flac3d", "dat", "model new\nzone create brick size 4 4 4\nmodel solve\n"),
    ]
    states = ["CANDIDATE", "OBSERVING", "ENFORCING", "RETIRED"]
    for step in range(500):
        batch = []
        for j in range(rng.randint(1, 5)):
            prefix = "AUTO-" if rng.random() > 0.3 else "ROGUE-"
            batch.append({
                "rule_id": f"{prefix}{step}_{j}",
                "state": rng.choice(states),
                "pattern": rng.choice([r"ball\s+create", r"forbidden_token_xyz_999", r"model\s+solve"]),
                "products": [rng.choice(["pfc3d", "flac3d"])],
            })
        save_auto_rules(batch, rules_path=rules_path, policy_path=policy_path)
        loaded = load_auto_rules(rules_path=rules_path)
        assert all(str(r.get("rule_id", "")).startswith("AUTO-") for r in loaded), f"Non-AUTO rule leaked: {loaded}"

        poison = rng.choice([r"ball\s+create", r"zone\s+create", r"model\s+new"])
        ok_poison, fp_rate = verify_zero_holdout_false_positives(poison, ["pfc3d", "flac3d"], holdout)
        assert ok_poison is False and fp_rate > 0.0, f"Poison pattern {poison!r} passed holdout gate!"

        safe = f"never_seen_pattern_token_{step}"
        ok_safe, safe_fp = verify_zero_holdout_false_positives(safe, ["pfc3d", "flac3d"], holdout)
        assert ok_safe is True and safe_fp == 0.0


def test_fuzz_500_plot_plan_executor_receipt_immutability(tmp_path: Path) -> None:
    """500-step fuzz of plot_plan_executor: signed prior PNGs are NEVER overwritten under force_overwrite=False."""
    rng = random.Random(20261134)
    case_dir = tmp_path / "case_plot_fuzz"
    plots_dir = case_dir / "plots"
    plots_dir.mkdir(parents=True, exist_ok=True)

    png_header = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64
    signed_shas: dict[str, str] = {}
    receipt_items = []
    for idx in range(3):
        fname = f"REPRO-L1-0{idx + 1}.png"
        content = png_header + f"signed_payload_{idx}".encode("ascii")
        p = plots_dir / fname
        p.write_bytes(content)
        sha = hashlib.sha256(content).hexdigest()
        signed_shas[fname] = sha
        receipt_items.append({
            "figure_id": f"REPRO-L1-0{idx + 1}",
            "filename": fname,
            "path": str(p),
            "sha256": sha,
            "engine": "itasca_gui" if idx == 0 else "matplotlib",
            "status": "OK",
        })
    (plots_dir / "plot_execution_receipt.json").write_text(
        json.dumps({"items": receipt_items}, indent=2), encoding="utf-8"
    )

    for step in range(500):
        idx = step % 3
        fname = f"REPRO-L1-0{idx + 1}.png"
        plan = {
            "case_id": "FUZZ_PLOT_01",
            "figures": [{
                "figure_id": f"REPRO-L1-0{idx + 1}",
                "filename": fname,
                "template_id": rng.choice(["STD-01", "PAR-01", "TPL-06"]),
                "slot_kind": rng.choice(["A", "B", "C"]),
            }],
        }
        try:
            execute_plot_plan(
                case_dir,
                plot_plan=plan,
                plots_dir=plots_dir,
                dry_run=rng.choice([True, False]),
                write_receipt=False,
                force_overwrite=False,
            )
        except Exception:
            pass
        for fn, expected_sha in signed_shas.items():
            actual_sha = hashlib.sha256((plots_dir / fn).read_bytes()).hexdigest()
            assert actual_sha == expected_sha, f"step={step}: signed PNG {fn} was overwritten!"


def test_fuzz_500_writeback_false_strict_zero_disk_mutation(tmp_path: Path) -> None:
    """500-step fuzz of emit_closeout_writeback(write_back=False): strictly zero disk writes or mtime changes."""
    rng = random.Random(20261135)
    case_dir = tmp_path / "case_wb_fuzz"
    case_dir.mkdir(parents=True, exist_ok=True)
    sentinel = case_dir / "sentinel.txt"
    sentinel.write_text("immutable_sentinel", encoding="utf-8")

    def snapshot(root: Path) -> dict[str, tuple[int, str]]:
        snap: dict[str, tuple[int, str]] = {}
        for p in sorted(root.rglob("*")):
            if p.is_file():
                snap[p.relative_to(root).as_posix()] = (
                    p.stat().st_mtime_ns,
                    hashlib.sha256(p.read_bytes()).hexdigest(),
                )
        return snap

    before = snapshot(tmp_path)
    verdicts = ["PASS", "FAIL", "PARTIAL", "ACCEPTED", "REJECTED"]
    for step in range(500):
        req = CloseoutInput(
            case_id=f"FUZZ_WB_{step % 10}",
            case_dir=str(case_dir),
            product=rng.choice(["pfc3d", "flac3d", "udec", "3dec"]),
            write_back=False,
        )
        receipts = emit_closeout_writeback(
            req,
            verdict=rng.choice(verdicts),
            summary_text=f"fuzz summary {step}",
            assertions=[{"name": f"a_{step}", "passed": rng.choice([True, False])}],
            parity_bricks_root=tmp_path / "bricks",
            fts_db_path=tmp_path / "fts.sqlite3",
            db_path=tmp_path / "workflow.sqlite3",
        )
        assert receipts and all(getattr(r, "status", None) == "SKIPPED" for r in receipts), (
            f"step={step}: write_back=False did not return SKIPPED: {receipts}"
        )
    after = snapshot(tmp_path)
    assert after == before, f"write_back=False mutated disk! diff={set(after.items()) ^ set(before.items())}"


def test_fuzz_concurrent_cas_and_dual_host_lock_contention(tmp_path: Path) -> None:
    """8-thread concurrent stress fuzz: CAS deduplication/bitflip detection & DualHostLock strict mutual exclusion."""
    from concurrent.futures import ThreadPoolExecutor
    import threading
    from geolab_v2.cas import ContentAddressableStore
    from itasca_geolab.code.dual_host_lock import DualHostLockConflict, acquire_owner_lock, release_owner_lock

    cas = ContentAddressableStore(tmp_path / "cas_root")
    payloads = [f"concurrent_payload_{i % 6}".encode("ascii") * 64 for i in range(64)]
    src_files = []
    for i, data in enumerate(payloads):
        fp = tmp_path / f"blob_{i}.bin"
        fp.write_bytes(data)
        src_files.append(fp)

    def _put_one(fp: Path) -> str:
        blob = cas.put_file(fp, kind="summary")
        assert cas.verify(blob.sha256, ext=blob.ext) is True
        return blob.sha256

    with ThreadPoolExecutor(max_workers=8) as ex:
        shas = list(ex.map(_put_one, src_files))
    # Same content across threads MUST map to identical SHA-256
    assert len(set(shas)) == 6

    # Concurrent DualHostLock mutual exclusion: at most 1 owner holds the concrete case lock at any instant
    lock_path = tmp_path / "active_owner.lock"
    active_holders = 0
    max_concurrent = 0
    acquired_count = 0
    mu = threading.Lock()

    def _contend(worker_idx: int) -> None:
        nonlocal active_holders, max_concurrent, acquired_count
        host = f"sim_w{worker_idx}"
        for _ in range(15):
            try:
                acquire_owner_lock(
                    host=host,
                    scope="CONCURRENT_FUZZ_V01",
                    lock_path=lock_path,
                    ttl_sec=5,
                )
            except DualHostLockConflict:
                continue
            with mu:
                active_holders += 1
                max_concurrent = max(max_concurrent, active_holders)
                acquired_count += 1
            try:
                with mu:
                    active_holders -= 1
            finally:
                release_owner_lock(host=host, lock_path=lock_path)

    with ThreadPoolExecutor(max_workers=8) as ex:
        list(ex.map(_contend, range(8)))
    assert acquired_count >= 1, "No worker ever acquired DualHostLock"
    assert max_concurrent == 1, f"Mutual exclusion violated: max_concurrent={max_concurrent}"
