"""Behavioral evidence through registered MCP handlers and independent processes."""
import asyncio
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
from fastmcp import FastMCP

from itasca_mcp.tools import execute_code, execute_task
from itasca_personal import case_workflow as policy
from itasca_personal.case_closeout import register as register_closeout
from itasca_personal.case_render import RestoreOnly, render_case


@pytest.fixture
def registered(tmp_path, monkeypatch):
    # The server must be able to say which engine it drives: preflight refuses a
    # case whose declared product differs from this server's own bridge port.
    monkeypatch.setenv('ITASCA_MCP_BRIDGE_URL', 'http://127.0.0.1:9012')
    render = tmp_path / 'render.py'
    render.write_text('from itasca_personal import gui_diag_recipes\nrender_case()\n')
    solve = tmp_path / 'solve.py'
    solve.write_text('print("solve")\n')
    (tmp_path / 'state.sav').write_bytes(b'physical-state')
    # 'product' is mandatory now: preflight refuses a case that does not say which
    # engine it belongs to, because on 2026-08 a PFC2D case reached the PFC3D bridge
    # and its 'model restore' shut the GUI down. The fixture declares pfc3d, which
    # matches ITASCA_MCP_BRIDGE_URL=9012 below.
    spec = {'probe': {'solve': str(solve), 'render': str(render), 'work': str(tmp_path),
                     'product': 'pfc3d',
                     'pinned': {str(render): policy.digest(render), str(solve): policy.digest(solve)},
                     'figures': [{'id': 'state-cn', 'stage': 'state'}]}}
    manifest = tmp_path / 'entries.json'
    manifest.write_text(json.dumps(spec))
    monkeypatch.setattr(policy, 'MANIFEST', manifest)
    monkeypatch.setattr(policy, 'STATE', tmp_path / 'ttl.sqlite3')
    mcp = FastMCP('guard-test')
    execute_task.register(mcp)
    execute_code.register(mcp)
    register_closeout(mcp)
    return mcp, render, manifest


def call(mcp, name, arguments):
    return asyncio.run(mcp.call_tool(name, arguments)).structured_content


def test_real_handlers_refuse_raw_plot_and_old_entry_before_bridge(registered, monkeypatch, tmp_path):
    mcp, _, _ = registered
    async def forbidden():
        pytest.fail('Rejected work reached the bridge')
    monkeypatch.setattr(execute_task, 'get_bridge_client', forbidden)
    monkeypatch.setattr(execute_code, 'get_bridge_client', forbidden)
    old = tmp_path / 'old.py'
    old.write_text('print("old")')
    # execute_task enforces case_workflow directly (DEP-3); execute_code enforces via VisibleGuiWorkflow middleware
    from itasca_geolab.gui.gui_workflow import VisibleGuiWorkflow
    mcp_mw = FastMCP('guard-mw-test')
    mcp_mw.add_middleware(VisibleGuiWorkflow())
    execute_code.register(mcp_mw)
    for target_mcp, tool, arguments in [
        (mcp_mw, 'itasca_execute_code', {'code': 'it.command("plot x item modify 1")'}),
        (mcp, 'itasca_execute_task', {'entry_script': str(old), 'description': 'old'}),
    ]:
        result = call(target_mcp, tool, arguments)
        assert result['ok'] is False
        assert result['error']['code'] in {'case_workflow_rejected', 'gui_preflight_failed'}
        assert result['error']['details']['dispatched'] is False


def test_real_handler_ttl_survives_three_processes(registered, tmp_path):
    _, render, manifest = registered
    code = '''
import asyncio,json,sys
from pathlib import Path
from fastmcp import FastMCP
from itasca_personal import case_workflow as p
from itasca_mcp.tools import execute_task as t
p.MANIFEST=Path(sys.argv[1]);p.STATE=Path(sys.argv[2])
class Bridge:
 async def execute_task(self, **kwargs):
  return {'status':'pending'}
 async def execute_code(self, **kwargs):
  return {'status':'success', 'data':{}}
async def bridge():return Bridge()
t.get_bridge_client=bridge
m=FastMCP('process');t.register(m)
async def main():
 r=await m.call_tool('itasca_execute_task',{'entry_script':sys.argv[3],'description':'TTL restart probe'})
 print(json.dumps(r.structured_content))
asyncio.run(main())
'''
    src_root = str(Path(__file__).resolve().parents[1] / "src")
    child_env = os.environ.copy()
    child_env["PYTHONPATH"] = src_root + (os.pathsep + child_env["PYTHONPATH"] if child_env.get("PYTHONPATH") else "")
    results = []
    for _ in range(3):
        output = subprocess.run([sys.executable, '-c', code, str(manifest), str(tmp_path / 'ttl.sqlite3'), str(render)],
                                env=child_env, check=True, capture_output=True, text=True)
        results.append(json.loads(output.stdout.strip().splitlines()[-1]))
    assert [r['ok'] for r in results] == [True, True, False]
    assert [r['data']['case_workflow']['reservations'][0]['hop'] for r in results[:2]] == [1, 2]
    assert 'third hop blocked' in results[2]['error']['message']
    # A new SAV generation gets its own budget. Competing MCP processes must
    # atomically reserve exactly two slots, with no lost update or third submit.
    from concurrent.futures import ThreadPoolExecutor
    (tmp_path / 'state.sav').write_bytes(b'new-generation')
    def submit(_):
        output = subprocess.run([sys.executable, '-c', code, str(manifest), str(tmp_path / 'ttl.sqlite3'), str(render)],
                                env=child_env, check=True, capture_output=True, text=True)
        return json.loads(output.stdout.strip().splitlines()[-1])
    with ThreadPoolExecutor(max_workers=4) as pool:
        concurrent = list(pool.map(submit, range(4)))
    assert sum(result['ok'] for result in concurrent) == 2
    assert sorted(result['data']['case_workflow']['reservations'][0]['hop']
                  for result in concurrent if result['ok']) == [1, 2]
    record = policy.authorize_repair('probe', authorization_ref=str(manifest),
                                     reason='quantity labels', scope='legend repair only')
    with ThreadPoolExecutor(max_workers=4) as pool:
        repaired = list(pool.map(submit, range(4)))
    assert sum(result['ok'] for result in repaired) == 2
    reservations = [result['data']['case_workflow']['reservations'][0]
                    for result in repaired if result['ok']]
    assert sorted(row['hop'] for row in reservations) == [1, 2]
    assert all(row['repair_id'] == record['repair_id'] for row in reservations)


def test_failed_submission_consumes_hop_and_source_changes_rejected(registered, monkeypatch):
    mcp, render, _ = registered
    async def failed():
        raise ConnectionError('offline')
    monkeypatch.setattr(execute_task, 'get_bridge_client', failed)
    arguments = {'entry_script': str(render), 'description': 'failure'}
    result = call(mcp, 'itasca_execute_task', arguments)
    assert not result['ok']
    assert result['error']['details']['case_workflow']['reservations'][0]['hop'] == 1
    second = call(mcp, 'itasca_execute_task', arguments)
    assert second['error']['details']['case_workflow']['reservations'][0]['hop'] == 2
    third = call(mcp, 'itasca_execute_task', arguments)
    assert third['error']['code'] == 'case_workflow_rejected'
    assert 'third hop blocked' in third['error']['message']
    render.write_text('render_case() # changed')
    result = call(mcp, 'itasca_execute_task', arguments)
    assert result['error']['code'] == 'case_workflow_rejected'
    assert 'changed' in result['error']['message']


def test_render_failure_never_solves_or_changes_sav(tmp_path):
    (tmp_path / 'work').mkdir()
    (tmp_path / 'evidence').mkdir()
    sav = tmp_path / 'work' / 'BBM_Geometry.sav'
    sav.write_bytes(b'original')
    commands = []
    class Engine:
        def command(self, text):
            commands.append(text)
        def cycle(self):
            return 420
    class Recipes:
        # tunnelbbm now dispatches through its own recipe name (the shared
        # diag_official_copy remains the fallback for its older views), so the
        # stand-in has to expose what case_render resolves for this stage.
        def diag_tunnelbbm_copy(self, it, *args, **kwargs):
            it.command('plot x export bitmap')
            raise RuntimeError('injected export failure')
    with pytest.raises(RuntimeError, match='export failure'):
        render_case(Engine(), Recipes(), 'tunnelbbm', tmp_path)
    receipt = json.loads((tmp_path / 'evidence' / 'render-receipt.json').read_text())
    assert receipt['status'] == 'failed'
    assert receipt['stages'][0]['state_unchanged'] is True
    assert sav.read_bytes() == b'original'
    assert all(c.startswith(('model restore ', 'plot ')) for c in commands)
    with pytest.raises(ValueError):
        RestoreOnly(Engine()).command('model solve')


def test_restore_only_forwards_reads_but_not_writes():
    """A recipe may READ the model to compute a camera; it may not write.

    rockslide's pre_figures averages block positions to place the camera, and the
    guard used to hide `rblock` from it, so a legal read failed as if it were a
    write. The boundary that matters is read vs. write, not touched vs. untouched.
    """
    class Engine:
        rblock = 'the read handle'
        def command(self, text):
            return 'ran: ' + text

    guard = RestoreOnly(Engine())
    assert guard.rblock == 'the read handle'          # read passes through
    assert guard.command("plot 'x' export bitmap") == "ran: plot 'x' export bitmap"
    for forbidden in ('model solve', 'model restore x', 'ball delete'):
        with pytest.raises(ValueError):
            guard.command(forbidden)


def test_incomplete_closeout_rejected_by_registered_handler(registered):
    mcp, _, _ = registered
    result = call(mcp, 'itasca_case_closeout', {'case_id': 'probe'})
    assert not result['ok']
    assert result['error']['code'] == 'case_closeout_rejected'


def test_closeout_binds_stage_image_and_physical_evidence(registered, monkeypatch, tmp_path):
    from itasca_personal import index
    mcp, render, manifest = registered
    evidence = tmp_path / 'evidence'
    evidence.mkdir()
    spec = json.loads(manifest.read_text())
    note = tmp_path / 'human.md'
    note.write_text(render.name)
    spec['probe']['human_note'] = str(note)
    manifest.write_text(json.dumps(spec))
    image = evidence / 'state-cn.png'
    image.write_bytes(b'current-png')
    sav = tmp_path / 'state.sav'
    physics = evidence / 'physics.json'
    physics.write_text(json.dumps({'status': 'completed', 'errors': []}))
    row = {'stage': 'state', 'cycle_before': 42, 'cycle_after': 42,
           'sav_before': policy.digest(sav), 'sav_after': policy.digest(sav),
           'state_unchanged': True, 'exports': [str(image)]}
    receipt = {'status': 'completed', 'stages': [row]}
    receipt_path = evidence / 'render-receipt.json'
    receipt_path.write_text(json.dumps(receipt))
    review = {'images': {'state-cn.png': dict.fromkeys(
        ['object', 'quantity', 'stage', 'unit', 'chinese', 'official_composition'], True)},
        'machine_entry_id': 'fixture', 'physical': {'receipt': str(physics),
        'sha256': policy.digest(physics), 'accepted': True}}
    review['images']['state-cn.png']['sha256'] = policy.digest(image)
    review_path = evidence / 'render-review.json'
    review_path.write_text(json.dumps(review))
    monkeypatch.setattr(index, 'read_entry', lambda **kwargs: {'text': render.name})
    class ClosedSocket:
        def __enter__(self): return self
        def __exit__(self, *args): pass
        def settimeout(self, value): pass
        def connect_ex(self, address): return 1
    from types import SimpleNamespace
    monkeypatch.setattr('itasca_personal.case_closeout.socket', SimpleNamespace(socket=ClosedSocket))
    assert call(mcp, 'itasca_case_closeout', {'case_id': 'probe'})['ok']
    sav.write_bytes(b'changed-after-review')
    rejected = call(mcp, 'itasca_case_closeout', {'case_id': 'probe'})
    assert not rejected['ok']
    assert 'stale' in rejected['error']['message']


def test_closeout_rejection_carries_actionable_next_actions(registered):
    """A rejection must say what to fix, not just that something is wrong.

    next_actions lives in `data` on both the accepted and the rejected path. It
    used to sit in error.details on rejection and in data on success, so a caller
    had to know which branch it was in before it knew where to look.
    """
    mcp, _, _ = registered
    result = call(mcp, 'itasca_case_closeout', {'case_id': 'probe'})
    assert not result['ok']
    actions = result['data']['next_actions']
    assert actions, 'rejection must propose a next step'
    assert all(isinstance(a, str) and a.strip() for a in actions)
    # The first rejection here is 'formal rendering has not completed'.
    assert any('render' in a.lower() for a in actions)
    assert result['data']['accepted'] is False


def test_bilingual_pair_that_is_byte_identical_is_rejected(monkeypatch, tmp_path):
    """'chinese: true' is a self-declaration; the gate must look at the pixels.

    The caption channel used to be 'plot title text', which the engine accepts
    and draws nothing for on these plots, so the cn file was the en file byte
    for byte while the review still said chinese=true. Comparing the two hashes
    is the only mechanical check that cannot be talked around.
    """
    from itasca_personal import index
    from itasca_personal.case_closeout import register as register_here
    from itasca_personal import case_closeout as closeout_module
    spec = {'probe': {'solve': str(tmp_path / 'solve.py'), 'render': str(tmp_path / 'render.py'),
                      'work': str(tmp_path),
                      'figures': [{'id': 'state-en', 'stage': 'state'},
                                  {'id': 'state-cn', 'stage': 'state'}]}}
    (tmp_path / 'solve.py').write_text('print("solve")\n')
    (tmp_path / 'render.py').write_text('from itasca_personal import gui_diag_recipes\n')
    manifest = tmp_path / 'entries.json'
    manifest.write_text(json.dumps(spec))
    monkeypatch.setattr(policy, 'MANIFEST', manifest)
    note = tmp_path / 'human.md'
    note.write_text((tmp_path / 'render.py').name)
    spec['probe']['human_note'] = str(note)
    manifest.write_text(json.dumps(spec))

    evidence = tmp_path / 'evidence'
    evidence.mkdir()
    sav = tmp_path / 'state.sav'
    sav.write_bytes(b'physical-state')
    same = b'same-pixels'
    (evidence / 'state-en.png').write_bytes(same)
    (evidence / 'state-cn.png').write_bytes(same)          # identical on purpose
    physics = evidence / 'physics.json'
    physics.write_text(json.dumps({'status': 'completed', 'errors': []}))
    row = {'stage': 'state', 'cycle_before': 42, 'cycle_after': 42,
           'sav_before': policy.digest(sav), 'sav_after': policy.digest(sav),
           'state_unchanged': True,
           'exports': [str(evidence / 'state-en.png'), str(evidence / 'state-cn.png')]}
    (evidence / 'render-receipt.json').write_text(json.dumps({'status': 'completed', 'stages': [row]}))
    images = {}
    for name in ('state-en.png', 'state-cn.png'):
        images[name] = dict.fromkeys(
            ['object', 'quantity', 'stage', 'unit', 'chinese', 'official_composition'], True)
        images[name]['sha256'] = policy.digest(evidence / name)
    review = {'images': images, 'machine_entry_id': 'fixture',
              'physical': {'receipt': str(physics), 'sha256': policy.digest(physics),
                           'accepted': True}}
    (evidence / 'render-review.json').write_text(json.dumps(review))
    monkeypatch.setattr(index, 'read_entry', lambda **kwargs: {'text': 'render.py'})

    class ClosedSocket:
        def __enter__(self): return self
        def __exit__(self, *args): pass
        def settimeout(self, value): pass
        def connect_ex(self, address): return 1
    from types import SimpleNamespace
    monkeypatch.setattr('itasca_personal.case_closeout.socket', SimpleNamespace(socket=ClosedSocket))
    monkeypatch.delenv('ITASCA_MCP_BRIDGE_URL', raising=False)

    with pytest.raises(ValueError, match='Bilingual pair is byte-identical'):
        closeout_module.closeout('probe')

    # And once the two really differ, the same evidence passes.
    (evidence / 'state-cn.png').write_bytes(b'different-pixels')
    review['images']['state-cn.png']['sha256'] = policy.digest(evidence / 'state-cn.png')
    (evidence / 'render-review.json').write_text(json.dumps(review))
    assert closeout_module.closeout('probe')['status'] == 'accepted'


def test_only_the_servers_own_port_has_to_be_free(monkeypatch, tmp_path):
    """A parallel session on another product must not block this case.

    Requiring all of 9011-9016 turned closeout into a test of 'is the machine
    idle', which a multi-session workflow can never satisfy.
    """
    from itasca_personal.case_closeout import _ports_to_check
    monkeypatch.setenv('ITASCA_MCP_BRIDGE_URL', 'http://127.0.0.1:9012')
    assert _ports_to_check() == [9012]
    monkeypatch.setenv('ITASCA_MCP_BRIDGE_URL', 'http://127.0.0.1:9014')
    assert _ports_to_check() == [9014]
    # An unresolvable identity must not turn the gate into a no-op.
    monkeypatch.delenv('ITASCA_MCP_BRIDGE_URL', raising=False)
    assert _ports_to_check() == list(range(9011, 9017))
    monkeypatch.setenv('ITASCA_MCP_BRIDGE_URL', 'not-a-url')
    assert _ports_to_check() == list(range(9011, 9017))


def test_other_product_port_being_open_does_not_block_closeout(monkeypatch, tmp_path):
    """End to end: 9013 busy, our own port free, the evidence complete -> accepted."""
    from itasca_personal import index
    from itasca_personal import case_closeout as closeout_module
    spec = {'probe': {'solve': str(tmp_path / 'solve.py'), 'render': str(tmp_path / 'render.py'),
                      'work': str(tmp_path),
                      'figures': [{'id': 'state-en', 'stage': 'state'},
                                  {'id': 'state-cn', 'stage': 'state'}]}}
    (tmp_path / 'solve.py').write_text('print("solve")\n')
    (tmp_path / 'render.py').write_text('from itasca_personal import gui_diag_recipes\n')
    note = tmp_path / 'human.md'
    note.write_text('render.py')
    spec['probe']['human_note'] = str(note)
    manifest = tmp_path / 'entries.json'
    manifest.write_text(json.dumps(spec))
    monkeypatch.setattr(policy, 'MANIFEST', manifest)

    evidence = tmp_path / 'evidence'
    evidence.mkdir()
    sav = tmp_path / 'state.sav'
    sav.write_bytes(b'physical-state')
    (evidence / 'state-en.png').write_bytes(b'english-pixels')
    (evidence / 'state-cn.png').write_bytes(b'chinese-pixels')
    physics = evidence / 'physics.json'
    physics.write_text(json.dumps({'status': 'completed', 'errors': []}))
    row = {'stage': 'state', 'cycle_before': 42, 'cycle_after': 42,
           'sav_before': policy.digest(sav), 'sav_after': policy.digest(sav),
           'state_unchanged': True,
           'exports': [str(evidence / 'state-en.png'), str(evidence / 'state-cn.png')]}
    (evidence / 'render-receipt.json').write_text(json.dumps({'status': 'completed', 'stages': [row]}))
    images = {}
    for name in ('state-en.png', 'state-cn.png'):
        images[name] = dict.fromkeys(
            ['object', 'quantity', 'stage', 'unit', 'chinese', 'official_composition'], True)
        images[name]['sha256'] = policy.digest(evidence / name)
    review = {'images': images, 'machine_entry_id': 'fixture',
              'physical': {'receipt': str(physics), 'sha256': policy.digest(physics),
                           'accepted': True}}
    (evidence / 'render-review.json').write_text(json.dumps(review))
    monkeypatch.setattr(index, 'read_entry', lambda **kwargs: {'text': 'render.py'})

    busy = {9013}       # another product's GUI, i.e. a parallel session

    class SelectiveSocket:
        def __init__(self): pass
        def __enter__(self): return self
        def __exit__(self, *args): pass
        def settimeout(self, value): pass
        def connect_ex(self, address): return 0 if address[1] in busy else 1
    from types import SimpleNamespace
    monkeypatch.setattr('itasca_personal.case_closeout.socket', SimpleNamespace(socket=SelectiveSocket))
    monkeypatch.setenv('ITASCA_MCP_BRIDGE_URL', 'http://127.0.0.1:9012')

    assert closeout_module.closeout('probe')['status'] == 'accepted'

    # The same busy port blocks when our own port IS the busy one.
    monkeypatch.setenv('ITASCA_MCP_BRIDGE_URL', 'http://127.0.0.1:9013')
    with pytest.raises(ValueError, match='GUI/bridge port remains open: 9013'):
        closeout_module.closeout('probe')


def test_closeout_next_actions_are_reason_specific():
    """Different rejection reasons must not collapse to the same generic advice."""
    from itasca_personal.case_closeout import _next_actions_on_reject
    port = _next_actions_on_reject('GUI/bridge port remains open: 9012')
    stale = _next_actions_on_reject('Simulation changed or render evidence is stale')
    note = _next_actions_on_reject('Human note still points to an obsolete entry')
    assert any('stop_itasca_mcp_gui' in a for a in port)
    assert any('re-render' in a.lower() or 'Re-render' in a for a in stale)
    assert any('Obsidian' in a for a in note)
    assert port != stale != note


@pytest.mark.parametrize('code', [
    'exec("print(1)")',
    'import runpy; runpy.run_path("render.py")',
    'from itasca_personal import gui_diag_recipes as diag',
    'it.command("plot x export\\x20bitmap")',
    'it.command("plot x item " "modify 1")',
    'cmd = "plot x item modify 1"; it.command(cmd)',
    'cmd = "plot x item " + "modify 1"; it.command(cmd)',
    'it.command(f"plot {name} item modify 1")',
    'it.command("program call \'render.py\'")',
])
def test_alternate_loaders_rejected_before_bridge(registered, monkeypatch, code):
    from itasca_geolab.gui.gui_workflow import VisibleGuiWorkflow
    mcp_mw = FastMCP('guard-alt-test')
    mcp_mw.add_middleware(VisibleGuiWorkflow())
    execute_code.register(mcp_mw)
    async def forbidden():
        pytest.fail('Alternate loader reached bridge')
    monkeypatch.setattr(execute_code, 'get_bridge_client', forbidden)
    result = call(mcp_mw, 'itasca_execute_code', {'code': code})
    assert result['error']['code'] in {'case_workflow_rejected', 'gui_preflight_failed'}
    assert result['error']['details']['dispatched'] is False


@pytest.mark.parametrize('command', ['plot x show\nmodel solve', 'plot x show; model cycle 1',
                                     'plot x title [fish_function]'])
def test_recipe_rejects_command_injection(command):
    class Engine:
        def command(self, text):
            pytest.fail('Injected recipe reached engine')
    with pytest.raises(ValueError):
        RestoreOnly(Engine()).command(command)


def test_physics_and_queries_still_dispatch(registered, monkeypatch):
    mcp, _, _ = registered
    seen = []
    class Bridge:
        async def execute_code(self, **kwargs):
            seen.append(kwargs['code'])
            return {'status': 'success', 'stdout': '', 'data': {}}
    async def bridge():
        return Bridge()
    monkeypatch.setattr(execute_code, 'get_bridge_client', bridge)
    for code in ['print(it.cycle())', 'it.command("model solve ratio-average 1e-5")',
                 'it.command("plot \'Live\' show")',
                 '# plot x item modify 1\nprint(1)',
                 'print("plot item modify is documented here")',
                 'import re\nprint(bool(re.compile("x").match("x")))']:
        assert call(mcp, 'itasca_execute_code', {'code': code})['ok']
    assert len(seen) == 6


def test_gui_job_rejects_before_engine_contact(registered, monkeypatch, tmp_path):
    from itasca_personal import gui_job
    mcp, _, _ = registered
    async def prepare(url):
        return {'product': 'pfc3d', 'port': 9011, 'started': False,
                'instance': {'instance_id': 'fixture', 'pid': 42}}
    async def forbidden(*args):
        pytest.fail('Rejected job reached engine')
    monkeypatch.setattr(gui_job, 'prepare_gui', prepare)
    monkeypatch.setattr(gui_job, '_same_instance', forbidden)
    gui_job.register(mcp, asyncio.Lock())
    opened = call(mcp, 'itasca_gui_job', {'action': 'open', 'work_dir': str(tmp_path)})
    job_id = opened['data']['job_id']
    result = call(mcp, 'itasca_gui_job', {'action': 'execute_code', 'job_id': job_id,
                                       'code': 'exec("print(1)")'})
    assert not result['ok']
    assert 'Dynamic code' in result['error']['message']


def test_render_failure_through_gui_dispatcher_never_submits_solve(registered, monkeypatch, tmp_path):
    from itasca_personal import gui_job
    mcp, render, _ = registered
    submitted = []
    async def prepare(url):
        return {'product': 'pfc3d', 'port': 9011, 'started': False,
                'instance': {'instance_id': 'fixture', 'pid': 42}}
    async def idle(*args):
        pass
    class Bridge:
        async def execute_task(self, **kwargs):
            submitted.append(kwargs['script_path'])
            return {'status': 'pending'}
        async def check_task_status(self, *args, **kwargs):
            return {'status': 'failed', 'data': {'error': 'injected render export failure'}}
    async def bridge():
        return Bridge()
    monkeypatch.setattr(execute_task, 'get_bridge_client', bridge)
    monkeypatch.setattr(gui_job, 'get_bridge_client', bridge)
    monkeypatch.setattr(gui_job, 'prepare_gui', prepare)
    monkeypatch.setattr(gui_job, '_same_instance', idle)
    monkeypatch.setattr(gui_job, '_require_idle', idle)
    gui_job.register(mcp, asyncio.Lock())
    async def scenario():
        opened = (await mcp.call_tool('itasca_gui_job', {'action': 'open', 'work_dir': str(tmp_path)})).structured_content
        job_id = opened['data']['job_id']
        await mcp.call_tool('itasca_gui_job', {'action': 'run', 'job_id': job_id, 'entry_script': str(render)})
        async def terminal():
            while True:
                status = (await mcp.call_tool('itasca_gui_job', {'action': 'status', 'job_id': job_id})).structured_content
                if status['data']['state'] != 'running':
                    return status
                await asyncio.sleep(0.01)
        return await asyncio.wait_for(terminal(), timeout=10)
    result = asyncio.run(scenario())
    assert result['data']['state'] == 'failed'
    assert submitted == [str(render)]



def test_explicit_repair_preserves_base_and_failed_hops(registered, monkeypatch):
    import sqlite3
    mcp, render, manifest = registered
    async def offline():
        raise ConnectionError('offline')
    monkeypatch.setattr(execute_task, 'get_bridge_client', offline)
    args = {'entry_script': str(render), 'description': 'repair regression'}
    approval = dict(authorization_ref=str(render),
                    reason='Incorrect principal-stress translation',
                    scope='Chinese quantities and legend visibility only; restore only')
    with pytest.raises(policy.WorkflowError, match='exhausted'):
        policy.authorize_repair('probe', **approval)
    for _ in range(2):
        assert not call(mcp, 'itasca_execute_task', args)['ok']
    assert 'third hop blocked' in call(mcp, 'itasca_execute_task', args)['error']['message']
    record = policy.authorize_repair('probe', **approval)
    assert policy.authorize_repair('probe', **approval) == record
    with pytest.raises(policy.WorkflowError, match='cannot be replaced'):
        policy.authorize_repair('probe', **dict(approval, authorization_ref=str(manifest)))
    for hop in (1, 2):
        result = call(mcp, 'itasca_execute_task', args)
        assert not result['ok']  # transport failure still spends the repair hop
        reservation = result['error']['details']['case_workflow']['reservations'][0]
        assert reservation['hop'] == hop
        assert reservation['repair_id'] == record['repair_id']
        assert reservation['authorization_ref'] == approval['authorization_ref']
    assert 'third hop blocked' in call(mcp, 'itasca_execute_task', args)['error']['message']
    # Reopening the durable store neither refunds failures nor rewrites history.
    assert policy.authorize_repair('probe', **approval) == record
    with sqlite3.connect(policy.STATE) as db:
        rows = db.execute('SELECT generation,hops FROM attempts').fetchall()
        assert len(rows) == 2 and [row[1] for row in rows] == [2, 2]
        assert sum(':repair:' in row[0] for row in rows) == 1
        assert db.execute('SELECT count(*) FROM repair_authorizations').fetchone()[0] == 1
    with pytest.raises(policy.WorkflowError, match='third hop blocked'):
        policy.reserve('probe', policy._snapshot_figures(policy.catalog()['probe']))


def test_repair_is_bound_to_snapshot_figures_and_review(registered):
    _, render, manifest = registered
    for _ in range(2):
        policy.preflight(entry_script=str(render))
    policy.authorize_repair('probe', authorization_ref=str(render), reason='labels', scope='legend')
    spec = policy.catalog()['probe']
    figures = policy._snapshot_figures(spec)
    for altered, pins in [(figures + [('renamed', figures[0][1])], spec['pinned']),
                          (figures, dict(spec['pinned'], extra='changed')),
                          ([(figures[0][0], 'changed-sav')], spec['pinned'])]:
        with pytest.raises(policy.WorkflowError, match='changed since the approval'):
            policy.reserve('probe', altered, reviewed_pins=pins)
    assert policy.preflight(entry_script=str(render), reserve_hops=False)['reservations'][0]['hop'] == 1
    assert policy.preflight(entry_script=str(render))['reservations'][0]['hop'] == 1
    (render.parent / 'state.sav').write_bytes(b'new-state-without-approval')
    with pytest.raises(policy.WorkflowError, match='changed since the approval'):
        policy.preflight(entry_script=str(render))


def test_drifted_authorization_names_the_file_and_asks_for_a_rebind(registered):
    """A moved implementation must not read like ten broken cases.

    On 2026-11-09 one edit to a shared helper invalidated ten authorizations at
    once. The old message ('does not match the SAVs, figures or reviewed
    implementation') named neither the cause nor the file, so the only way to
    tell 'the approval is stale' from 'the case is broken' was to read the code.
    """
    _, render, manifest = registered
    for _ in range(2):
        policy.preflight(entry_script=str(render))
    policy.authorize_repair('probe', authorization_ref=str(render), reason='labels', scope='legend')
    spec = policy.catalog()['probe']
    figures = policy._snapshot_figures(spec)

    drifted = dict(spec['pinned'], helper_sha256='moved-on')
    with pytest.raises(policy.WorkflowError) as caught:
        policy.reserve('probe', figures, reviewed_pins=drifted)
    message = str(caught.value)
    assert 'superseded implementation' in message
    assert 'helper_sha256' in message          # names the file, not just a verdict
    assert 're-bind' in message                # says what to do
    assert 'render budget' in message          # says what NOT to do

    # A changed figure set is a different cause and must not be reported as drift.
    with pytest.raises(policy.WorkflowError) as caught:
        policy.reserve('probe', [(figures[0][0], 'changed-sav')], reviewed_pins=spec['pinned'])
    message = str(caught.value)
    assert 'regenerated SAV' in message
    assert 'superseded implementation' not in message
    assert 'new authorization reference' in message



@pytest.mark.parametrize('source,stage,expected', [
    ('stress', 'excavate4', {1: '左：最小主应力 (Pa)', 2: '右：最大主应力 (Pa)'}),
    ('geometry', 'BBM_Geometry', {1: '左：围岩块体编号', 2: '红色：隧道开挖区', 3: '右：围岩块体编号'}),
    ('fragment', 'excavate2', {1: '第1步开挖碎块（按组着色）', 2: '第2步开挖碎块（按组着色）'}),
])
def test_official_copy_labels_actual_items_without_changing_camera_or_quantity(source, stage, expected):
    from itasca_personal.gui_diag_recipes import diag_official_copy
    commands = []
    class Engine:
        def command(self, command):
            commands.append(command)
    result = diag_official_copy(RestoreOnly(Engine()), source, 'diagnostic', 'unused', 'result.png', stage=stage)
    assert result['legends'] == expected
    assert all(' view ' not in command and 'color-by' not in command and 'color-options' not in command
               for command in commands)
    assert sum('export bitmap' in command for command in commands) == 1
    if source == 'stress':
        assert sum('labels-maximum 7' in command for command in commands) == 2
    if source == 'fragment':
        assert "plot 'diagnostic' item modify 3 legend active off" in commands
        assert "plot 'diagnostic' item modify 4 legend active off" in commands


def test_repair_requires_nonempty_explicit_decision(registered):
    with pytest.raises(policy.WorkflowError, match='explicit authorization'):
        policy.authorize_repair('probe', authorization_ref=' ', reason='labels', scope='legend')


@pytest.mark.parametrize('terminal', ['completed', 'failed', 'interrupted', 'not_found'])
def test_case_observation_transport_failures_keep_same_task(registered, monkeypatch, tmp_path, terminal):
    import httpx
    from itasca_mcp.bridge.client import ItascaBridgeClient
    from itasca_personal import gui_job
    mcp, render, _ = registered
    evidence = tmp_path / 'evidence'
    evidence.mkdir()
    image = evidence / 'state-cn.png'
    image.write_bytes(b'verified-recipe-output')
    (evidence / 'render-receipt.json').write_text(json.dumps({
        'status': 'completed', 'stages': [{'exports': [str(image)]}],
    }))
    submitted, observed = [], []
    errors = [TimeoutError('restore took longer than observation'),
              httpx.ReadError('temporary disconnect')]
    client = ItascaBridgeClient('http://fixture', 1, 1)
    async def send(message, timeout_s):
        observed.append(message['task_id'])
        if errors:
            raise errors.pop(0)
        return {'status': terminal}
    monkeypatch.setattr(client, '_send_request', send)
    class Bridge:
        async def execute_task(self, **kwargs):
            submitted.append(kwargs['script_path'])
            return {'status': 'pending', 'task_id': 'same-task'}
        check_task_status = client.check_task_status
    async def bridge():
        return Bridge()
    async def no_wait(*args):
        pass
    monkeypatch.setattr(execute_task, 'get_bridge_client', bridge)
    monkeypatch.setattr(gui_job, 'get_bridge_client', bridge)
    monkeypatch.setattr(gui_job.asyncio, 'sleep', no_wait)
    job_dir = tmp_path / 'job'
    job_dir.mkdir()
    job = gui_job.Job('probe', 'http://fixture', {
        'product': 'pfc3d', 'started': False,
        'instance': {'instance_id': 'fixture', 'pid': 42},
    }, job_dir, state='running')
    asyncio.run(gui_job._execute_case(mcp, job, render, {'phase': 'render'}, ''))
    assert submitted == [str(render)]
    assert len(observed) == 3 and len(set(observed)) == 1
    assert job.state == ('completed' if terminal == 'completed' else 'failed')
    assert job.error is None if terminal == 'completed' else 'solve will not be retried' in job.error
    receipt = json.loads((job_dir / 'run.json').read_text())
    assert receipt['task_id'] == job.task_id
    assert 'observation_error' not in receipt
    assert (tmp_path / 'state.sav').read_bytes() == b'physical-state'
    if terminal == 'completed':
        assert (job_dir / 'final.png').read_bytes() == image.read_bytes()


def test_product_mismatch_is_refused_before_the_bridge(monkeypatch, tmp_path):
    """A PFC2D case must not reach a PFC3D server.

    On 2026-08 rocktesting (SAV header "Name": "pfc2d") was submitted to the
    PFC3D bridge; 'model restore' answered "Data format error on restore
    (integer bytepack)" and the GUI shut itself down after writing one figure.
    The gate now compares the case's declared product with the product mapped
    from this server's own bridge port, before any dispatch.
    """
    monkeypatch.setenv('ITASCA_MCP_BRIDGE_URL', 'http://127.0.0.1:9012')  # pfc3d
    with pytest.raises(policy.WorkflowError, match='targets pfc2d'):
        policy._check_product('rocktesting', {'product': 'pfc2d'})
    # the matching product passes
    policy._check_product('softbonded', {'product': 'pfc3d'})
    # an undeclared product is refused rather than assumed
    with pytest.raises(policy.WorkflowError, match="no 'product'"):
        policy._check_product('mystery', {})
    # an unresolvable server identity must not turn the check into a no-op
    monkeypatch.delenv('ITASCA_MCP_BRIDGE_URL', raising=False)
    with pytest.raises(policy.WorkflowError, match='product is unknown'):
        policy._check_product('softbonded', {'product': 'pfc3d'})


def test_receipt_listing_the_same_export_twice_is_rejected(monkeypatch, tmp_path):
    """A duplicated row must not be counted as an extra image.

    softbonded reported 64 images for 54 files after a failed run rewrote the
    receipt with forward slashes and the next run appended backslash rows. The
    set comparison passed, so the duplicate was invisible; only len() exposed it.
    """
    from itasca_personal.case_closeout import _duplicate_export

    # forward-slash and backslash spellings of the same file count as one duplicate
    back = 'C:' + chr(92) + 'w' + chr(92) + 'e' + chr(92) + 'a.png'
    assert _duplicate_export(['C:/w/e/a.png', 'C:/w/e/b.png', back]) == 'a.png'
    assert _duplicate_export(['C:/w/e/a.png', 'C:/w/e/b.png']) is None
