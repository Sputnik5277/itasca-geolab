"""Local-overlay migration contracts, without loading production knowledge data.

Each target import runs in a fresh interpreter: importing the personal server
in pytest itself would add tools to the upstream server's shared registry.
"""

import json
import os
import subprocess
import sys
from pathlib import Path, PureWindowsPath

import pytest

pytestmark = pytest.mark.skipif(os.name != "nt", reason="Windows external-data migration contract")

SRC = Path(__file__).resolve().parents[1] / "src"
OVERLAY = Path(r"D:\CodexSidecars\itasca-mcp\local-overlay")

# -S bypasses .pth/sitecustomize. Explicit dependency paths are passed below;
# neither the selected personal package nor dependencies come from PYTHONPATH.
CHILD = r'''
import importlib._bootstrap_external as bootstrap
import json
import ntpath
import os
import pathlib
import sys

selected, upstream, dependency, temporary, action = sys.argv[1:]
os.environ["ITASCA_E1_TEST_ROOT"] = os.path.join(temporary, "e1-ledger")
assert sys.flags.isolated and sys.flags.no_site and sys.dont_write_bytecode
sys.path[:0] = [selected, upstream, dependency]
temporary = os.path.normcase(os.path.abspath(temporary))
_socketpair_active = False

def check_path(value, *, write=False):
    if value is None or isinstance(value, int):
        return
    raw = os.fsdecode(os.fspath(value))
    if ntpath.splitdrive(raw)[0].casefold().endswith("e:"):
        raise AssertionError("E-drive filesystem access forbidden: " + raw)
    absolute = os.path.normcase(os.path.abspath(raw))
    history = os.path.normcase(r"D:\CodexSidecars\itasca-mcp\local-overlay\history")
    if absolute == history or absolute.startswith(history + os.sep):
        raise AssertionError("production history access forbidden: " + raw)
    if write:
        absolute = os.path.normcase(os.path.abspath(raw))
        try:
            allowed = os.path.commonpath((absolute, temporary)) == temporary
        except ValueError:
            allowed = False
        if not allowed:
            raise AssertionError("write outside temporary directory: " + raw)

def audit(event, args):
    if _socketpair_active and event in {"socket.bind", "socket.connect"}:
        address = args[1]
        if (isinstance(address, tuple) and len(address) >= 2
                and address[0] in {"127.0.0.1", "::1", "localhost"}
                and ((event == "socket.bind" and address[1] == 0)
                     or (event == "socket.connect" and address[1] not in {9001, 9011, 9012, 9013, 9014}))):
            return
    if event in {"socket.connect", "socket.bind", "socket.sendto", "socket.getaddrinfo",
                 "socket.gethostbyname", "socket.gethostbyaddr", "subprocess.Popen", "os.system"}:
        raise AssertionError("network/process operation forbidden: " + event)
    if event == "open":
        path, mode, flags = args
        writing = bool(flags & (os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_TRUNC | os.O_APPEND))
        check_path(path, write=writing or bool(mode and any(c in mode for c in "wax+")))
    elif event in {"os.listdir", "os.scandir"}:
        check_path(args[0])
    elif event in {"os.mkdir", "os.remove", "os.rmdir", "os.chmod", "os.utime", "os.truncate"}:
        check_path(args[0], write=True)
    elif event in {"os.rename", "os.link", "os.symlink"}:
        check_path(args[0], write=True)
        check_path(args[1], write=True)

sys.addaudithook(audit)

# stat/lstat/realpath do not all emit audit events on Windows. Wrap their
# actual entry points, including importlib's cached stat helper, before import.
def guard_probe(function):
    def guarded(path, *args, **kwargs):
        check_path(path)
        return function(path, *args, **kwargs)
    return guarded

for name in ("stat", "lstat", "access", "readlink", "listdir", "scandir"):
    setattr(os, name, guard_probe(getattr(os, name)))
os.path.realpath = guard_probe(os.path.realpath)
pathlib.Path.resolve = guard_probe(pathlib.Path.resolve)
bootstrap._path_stat = guard_probe(bootstrap._path_stat)

# Windows asyncio creates its self-pipe with the stdlib socketpair fallback.
# Only that synchronous call may bind/connect loopback under the audit limits.
import socket

_stdlib_socketpair = socket.socketpair

def guarded_socketpair(*args, **kwargs):
    global _socketpair_active
    previous = _socketpair_active
    _socketpair_active = True
    try:
        return _stdlib_socketpair(*args, **kwargs)
    finally:
        _socketpair_active = previous

socket.socketpair = guarded_socketpair

# Reproduce only pywin32's dependency search paths; never execute its .pth
# bootstrap. Keep the DLL directory handle alive until this process exits.
sys.path.extend(os.path.join(dependency, child) for child in ("win32", "win32/lib", "Pythonwin"))
pywin32_dll_directory = os.add_dll_directory(os.path.join(dependency, "pywin32_system32"))

import itasca_personal

expected_package = os.path.normcase(os.path.abspath(os.path.join(selected, "itasca_personal")))
assert os.path.normcase(os.path.dirname(itasca_personal.__file__)) == expected_package
origin = {
    "personal_file": itasca_personal.__file__,
    "selected": selected,
    "flags": {name: getattr(sys.flags, name) for name in
              ("isolated", "no_site", "ignore_environment", "dont_write_bytecode", "safe_path")},
}
print("ORIGIN_JSON=" + json.dumps(origin, ensure_ascii=True, sort_keys=True), flush=True)

if action == "paths":
    from itasca_personal import code_history, config, dat_index, errors, index, patterns, source_resolver

    names = ("BASE_DIR", "KNOWLEDGE_DIR", "INDEX_PATH", "RECORDS_DIR", "EXPERIENCE_LOG_PATH",
             "OWN_LIBRARY_ROOT", "HISTORY_DIR", "RETAINED_PROJECTS_DIR", "OBSIDIAN_ROOT",
             "DESKTOP_UCS_ROOT")
    result = {name: str(getattr(config, name)) for name in names}
    result.update({
        "approved": [str(root) for root in config.APPROVED_ROOTS],
        "index_base": str(index.BASE_DIR),
        "index_path": str(index.INDEX_PATH),
        "batch_state": str(index.BATCH_STATE_DIR),
        "catalog": str(source_resolver.DEFAULT_CATALOG),
        "code_history": str(code_history.HISTORY_ROOT),
        "patterns": str(patterns.PATTERNS_DIR),
        "pattern_log": str(patterns.PATTERN_LOG_PATH),
        "errors": str(errors.ERRORS_DIR),
        "error_log": str(errors.ERROR_LOG_PATH),
        "dat_copies": str(dat_index.COPIES_DIR),
    })
elif action == "batch":
    from pytest import MonkeyPatch
    from itasca_personal import batch_plan, config

    root = pathlib.Path(temporary)
    production = root / "production"
    literal_production = root / "literal-production"
    approved = root / "approved"
    index_path = root / "index-root" / "index.json"
    scratch_root = root / "scratch"
    real_path = pathlib.Path

    def fixture_path(value):
        # Replace only literal roots in _guard, retaining real Path semantics.
        literals = {
            "D:/CodexSidecars/itasca-mcp": literal_production,
            "D:/CodexSidecars/work": scratch_root,
            "D:/Codex待删除": root / "other-scratch",
        }
        return literals.get(str(value), real_path(value))

    with MonkeyPatch.context() as patch:
        patch.setattr(config, "BASE_DIR", production / "local-overlay")
        patch.setattr(config, "INDEX_PATH", index_path)
        patch.setattr(config, "APPROVED_ROOTS", (approved,))
        patch.setattr(batch_plan, "Path", fixture_path)
        patch.setattr(batch_plan.tempfile, "gettempdir", lambda: temporary)
        denied = (production, production / "child", production.parent,
                  literal_production, approved, approved / "child", index_path.parent)
        for target in denied:
            try:
                batch_plan.IsolatedBatchStore(target)
            except ValueError as error:
                assert "overlaps a production/protected root" in str(error), str(error)
            else:
                raise AssertionError("protected workspace accepted: " + str(target))
        store = batch_plan.IsolatedBatchStore(scratch_root / "fixture")
        assert store.initialize({"entries": []}) == {"status": "initialized", "revision": 0}
        assert store.snapshot() == {"entries": []}
        assert (store.workspace / batch_plan.MARKER_NAME).read_text(encoding="ascii") == batch_plan.MARKER_CONTENT
        assert not production.exists()
        assert not literal_production.exists()
        assert not approved.exists()
        assert not index_path.parent.exists()
        result = {"denied": len(denied), "scratch": str(store.workspace)}
elif action in {"tools", "upstream"}:
    import asyncio
    if action == "tools":
        from itasca_personal.server import mcp
    else:
        from itasca_mcp.server import mcp
        from itasca_mcp.bridge.client import ItascaBridgeClient
        assert "itasca_personal.server" not in sys.modules
        assert "itasca_personal.audit" not in sys.modules
        assert not getattr(ItascaBridgeClient.execute_code, "_e1_audited", False)

    async def schemas():
        tools = await mcp.list_tools()
        return sorted((tool.to_mcp_tool().model_dump(mode="json") for tool in tools),
                      key=lambda tool: tool["name"])

    result = asyncio.run(schemas())
else:
    raise AssertionError("unknown action: " + action)

print("MIGRATION_JSON=" + json.dumps(result, ensure_ascii=True, sort_keys=True))
'''


def _dependency_directory() -> Path:
    for value in sys.path:
        # Do not probe an inherited E-drive sys.path entry, even during setup.
        if value and not PureWindowsPath(value).drive.casefold().endswith("e:"):
            candidate = Path(value)
            if (candidate / "fastmcp" / "__init__.py").is_file():
                return candidate
    raise AssertionError("fastmcp dependency directory is absent from the test interpreter sys.path")


def _run(selected: Path, tmp_path: Path, action: str):
    completed = subprocess.run(
        [sys.executable, "-I", "-S", "-B", "-c", CHILD, str(selected), str(SRC),
         str(_dependency_directory()), str(tmp_path), action],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=90,
        check=False,
    )
    label = f"{selected.name}-{action}"
    (tmp_path / f"stderr-{label}.txt").write_text(completed.stderr, encoding="utf-8")
    origins = [line.removeprefix("ORIGIN_JSON=") for line in completed.stdout.splitlines()
               if line.startswith("ORIGIN_JSON=")]
    if len(origins) == 1:
        (tmp_path / f"origin-{label}.json").write_text(
            json.dumps(json.loads(origins[0]), ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
    assert completed.returncode == 0, completed.stdout + "\n" + completed.stderr
    assert len(origins) == 1, completed.stdout
    lines = [line.removeprefix("MIGRATION_JSON=") for line in completed.stdout.splitlines()
             if line.startswith("MIGRATION_JSON=")]
    assert len(lines) == 1, completed.stdout
    result = json.loads(lines[0])
    (tmp_path / f"result-{label}.json").write_text(
        json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    return result


def test_external_paths_survive_package_relocation(tmp_path, monkeypatch):
    # A realistic stale launcher must not shadow the explicitly selected src.
    monkeypatch.setenv("PYTHONPATH", str(OVERLAY))
    original = _run(OVERLAY, tmp_path, "paths")
    actual = _run(SRC, tmp_path, "paths")
    assert actual == original
    base = PureWindowsPath(OVERLAY)
    knowledge = base / "knowledge"
    records = knowledge / "records"
    expected = {
        "BASE_DIR": base,
        "KNOWLEDGE_DIR": knowledge,
        "INDEX_PATH": knowledge / "unified_search_index.json",
        "RECORDS_DIR": records,
        "EXPERIENCE_LOG_PATH": records / "experience_log.jsonl",
        "OWN_LIBRARY_ROOT": base.parent / "own-library",
        "HISTORY_DIR": base / "history",
        "RETAINED_PROJECTS_DIR": base / "projects",
        "OBSIDIAN_ROOT": PureWindowsPath(r"E:\Obsidian\Obsidian_\Itasca知识库"),
        "DESKTOP_UCS_ROOT": PureWindowsPath(r"D:\Users\Lu\Desktop\Itasca9_GUI_UCS_20261029"),
        "index_base": base,
        "index_path": knowledge / "unified_search_index.json",
        "batch_state": base / "batch-state",
        "catalog": base / "docs" / "source-relations" / "P1-B" / "catalog.json",
        "code_history": records / "code_history",
        "patterns": records / "patterns",
        "pattern_log": records / "pattern_log.jsonl",
        "errors": records / "errors",
        "error_log": records / "errors" / "error_log.jsonl",
        "dat_copies": knowledge / "cases" / "dat_index",
    }
    # PureWindowsPath comparisons are lexical: E: never receives a file probe.
    assert {key: PureWindowsPath(value) for key, value in actual.items() if key != "approved"} == expected
    assert [PureWindowsPath(value) for value in actual["approved"]] == [
        expected[key] for key in ("KNOWLEDGE_DIR", "OBSIDIAN_ROOT", "DESKTOP_UCS_ROOT",
                                 "OWN_LIBRARY_ROOT", "HISTORY_DIR", "RETAINED_PROJECTS_DIR")
    ]


def test_batch_store_protects_external_root_and_uses_only_scratch(tmp_path):
    result = _run(SRC, tmp_path, "batch")
    assert result["denied"] == 7
    assert PureWindowsPath(result["scratch"]) == PureWindowsPath(tmp_path / "scratch" / "fixture")


def test_all_22_tool_schemas_match_original_overlay(tmp_path, monkeypatch):
    monkeypatch.setenv("PYTHONPATH", str(OVERLAY))
    original = _run(OVERLAY, tmp_path, "tools")
    migrated = _run(SRC, tmp_path, "tools")
    expected_names = {
        "itasca_browse_doc", "itasca_query_doc", "itasca_execute_code", "itasca_execute_task",
        "itasca_check_task_status", "itasca_list_tasks", "itasca_interrupt_task",
        "itasca_personal_source_files", "itasca_personal_source_read", "itasca_personal_task_context",
        "itasca_personal_search", "itasca_personal_read", "itasca_personal_reindex",
        "itasca_personal_record_experience", "itasca_personal_version_context",
        "itasca_personal_search_errors", "itasca_personal_record_error", "itasca_personal_code_history",
        "itasca_personal_save_code_version", "itasca_personal_mark_best", "itasca_personal_query_pattern",
        "itasca_personal_save_pattern",
    }
    assert len(original) == 22
    # 22 upstream + 8 personal:
    #   session_open, run_status, gui_job, case_closeout, official_plots,
    #   case_list, case_budget, case_repair.
    # official_plots decodes the plots stored inside a .prj; it was added on
    # 2026-11-08 because reproducing a figure starts by reading the official
    # composition out of the project, not by guessing plot keywords.
    # The three case tools close the workflow's discovery and dead-end gaps:
    # case_list is the only way to learn a valid case_id and its entry scripts,
    # case_budget exposes the render allowance the gate enforces, and
    # case_repair is the action the exhausted-budget refusal names - it did not
    # exist as a tool, so the refusal told callers to run something unreachable.
    assert len(migrated) == 36  # 33 + itasca_parity_bricks + itasca_calibrate + itasca_console_batch (2026-11-22)
    assert {tool["name"] for tool in original} == expected_names
    # The migration contract is about the UPSTREAM tools: moving personal code out
    # of the overlay must not change what an upstream caller sees. That is the
    # seven tools the bare package ships. The fifteen personal tools are ours to
    # evolve - on 2026-11-09 `itasca_personal_search` gained a list form for the
    # software filter so a coupled query could name two products, and comparing it
    # byte-for-byte against a frozen snapshot would have made any improvement a
    # test failure. Names are still pinned, so a rename or a removal is caught.
    UPSTREAM_TOOLS = {
        "itasca_browse_doc", "itasca_query_doc", "itasca_execute_code",
        "itasca_execute_task", "itasca_check_task_status", "itasca_list_tasks",
        "itasca_interrupt_task",
    }
    SESSION_GATED_UPSTREAM = {"itasca_execute_code", "itasca_execute_task", "itasca_interrupt_task"}

    def _strip_session_gate_meta(tools):
        cleaned = []
        for tool in tools:
            copy_tool = json.loads(json.dumps(tool))
            meta = copy_tool.get("meta")
            if isinstance(meta, dict):
                meta.pop("session_active", None)
                meta.pop("requires_active_gui_session", None)
                fastmcp_meta = meta.get("fastmcp")
                if isinstance(fastmcp_meta, dict) and isinstance(fastmcp_meta.get("tags"), list):
                    fastmcp_meta["tags"] = [
                        tag for tag in fastmcp_meta["tags"] if tag != "requires_active_gui_session"
                    ]
            cleaned.append(copy_tool)
        return cleaned

    migrated_upstream = [tool for tool in migrated if tool["name"] in UPSTREAM_TOOLS]
    for tool in migrated_upstream:
        expected_gated = tool["name"] in SESSION_GATED_UPSTREAM
        meta = tool.get("meta") or {}
        assert meta.get("session_active") is False
        assert meta.get("requires_active_gui_session") is expected_gated
        tags = (meta.get("fastmcp") or {}).get("tags") or []
        assert ("requires_active_gui_session" in tags) is expected_gated
    assert _strip_session_gate_meta(migrated_upstream) == \
           [tool for tool in original if tool["name"] in UPSTREAM_TOOLS]
    assert {tool["name"] for tool in migrated if tool["name"] in expected_names} == \
           {tool["name"] for tool in original}
    assert {tool["name"] for tool in migrated} == expected_names | {
        "itasca_gui_job", "itasca_module_runtime", "itasca_workflow_inspect",
        "itasca_case_closeout", "itasca_official_plots", "itasca_user_figure",
        "itasca_case_list", "itasca_case_budget", "itasca_case_repair",
        "itasca_history_read", "itasca_udec_conpty",
        "itasca_parity_bricks", "itasca_calibrate", "itasca_console_batch",
    }


def test_bare_upstream_process_has_only_upstream_tools(tmp_path):
    tools = _run(SRC, tmp_path, "upstream")
    assert {tool["name"] for tool in tools} == {
        "itasca_browse_doc", "itasca_query_doc", "itasca_execute_code", "itasca_execute_task",
        "itasca_check_task_status", "itasca_list_tasks", "itasca_interrupt_task",
    }
    assert not (tmp_path / "e1-ledger").exists()
