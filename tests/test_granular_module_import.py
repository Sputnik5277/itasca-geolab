import json
import os
import shutil
from pathlib import Path
from types import SimpleNamespace

import pytest

from itasca_personal import case_workflow, granular_adapter as adapter, module_capabilities as capabilities
from itasca_personal import module_engine, module_manifest as manifest


def _composition_spec():
    return {'schema_version':2,'panels':[
        {'id':'stress','axes':{'y_label':'Boundary stress'},'curves':[{'id':'xx','x':'step','y':'granular.wall.stress_xx','label':'XX'},
                                 {'id':'yy','x':'step','y':'granular.wall.stress_yy','label':'YY'}]},
        {'id':'volume','curves':[{'id':'vol','x':'step','y':'granular.strain.volume'}]}],
        'model':{'items':['ball','wall']}}


@pytest.fixture(autouse=True)
def synthetic_source_files(monkeypatch, tmp_path):
    document=json.loads(adapter.SOURCES.read_text(encoding='utf-8'))
    root=tmp_path/'official';root.mkdir()
    document['official_root']=str(root)
    declarations={'CompactSpecimen.dat':"fish history name '41' wsxx\nfish history name '42' wsyy\n",
                  'BiaxialTest.dat':"fish history name '51' wexx\nfish history name '52' weyy\nfish history name '53' wevol\n",
                  'LoadUnload.dat':"fish history name '51' weyy\nfish history name '52' wexx\nfish history name '53' wevol\n"}
    for name in ['Granular.prj','CompactSpecimen.dat','BiaxialTest.dat','LoadUnload.dat','StressUtilities.p2fis','MakeSpecimen.dat','Doall.dat']:
        (root/name).write_text(declarations.get(name,'synthetic source fixture'),encoding='utf-8')
    monkeypatch.setattr(adapter,'sources',lambda:document)
    monkeypatch.setattr(manifest,'SIDECAR',tmp_path/'overlay')
    monkeypatch.setattr(manifest,'MODULES',tmp_path/'no_source_modules')
    approval=tmp_path/'work/itasca-granular-modules-20261114/composition-authorization.json'
    approval.parent.mkdir(parents=True);approval.write_text('{"scope":"unit test"}',encoding='utf-8')


class GranularEngine:
    """Synthetic API fixture; never evidence of native engine acceptance."""
    def __init__(self):
        self.commands = []
        self.ball = SimpleNamespace(list=lambda: [SimpleNamespace(pos_x=lambda: 0., pos_y=lambda: 0., radius=lambda: .2)])
        walls = [(1, 'vesselBottom', 0., -.9, 0., -100.), (2, 'vesselRight', 1.1, 0., 100., 0.),
                 (3, 'vesselTop', 0., .9, 0., 100.), (4, 'vesselLeft', -1.1, 0., -100., 0.)]
        self.wall = SimpleNamespace(list=lambda: [SimpleNamespace(id=lambda row=row: row[0], name=lambda row=row: row[1],
            pos_x=lambda row=row: row[2], pos_y=lambda row=row: row[3], force_contact_x=lambda row=row: row[4],
            force_contact_y=lambda row=row: row[5], vertices=lambda: []) for row in walls])
        self.rows = {'41': [[10., -40.], [20., -50.]], '42': [[10., -40.], [20., -100.]],
                     '51': [[10., .01], [20., .1]], '52': [[10., -.01], [20., -.1]], '53': [[10., 0.], [20., 0.]]}
        self.history = SimpleNamespace(get=lambda name: self.rows[name])
        values = dict(filename='dense', ballFriction=.3, wallFriction=0., lx0=2., ly0=2., rate=.2, target=.1)
        self.fish = SimpleNamespace(get=lambda name: values[name])

    def cycle(self):
        return 20

    def command(self, text):
        self.commands.append(text)
        if 'export bitmap filename ' in text or 'export datafile filename ' in text:
            Path(text.split("filename '", 1)[1].split("'", 1)[0]).write_bytes(b'fake-export')


@pytest.fixture
def imported(monkeypatch, tmp_path):
    monkeypatch.setattr(manifest, 'REGISTRY', tmp_path/'registry')
    monkeypatch.setattr(case_workflow, 'STATE', tmp_path/'attempts.sqlite3')
    monkeypatch.setenv('ITASCA_MCP_BRIDGE_URL', 'http://127.0.0.1:9014')
    engine = GranularEngine()
    source = tmp_path/'source.sav'; source.write_bytes(b'fake-existing-checkpoint')
    restore = tmp_path/'restore.json'
    restore.write_text(json.dumps({'request': {'arguments': {'code': "it.command(\"model restore '"+source.as_posix()+"'\")"}},
        'response': {'structuredContent': {'ok': True, 'data': {'bridge_instance': {'pid': os.getpid()}}}}}), encoding='utf-8')
    labels = {binding['history_name']: binding['source_details']['fish'] for binding in adapter.monitor_bindings('biaxial').values()}
    label_ref = tmp_path/'labels.json'; label_ref.write_text(json.dumps(labels), encoding='utf-8')
    identity = adapter.identity(engine)
    inspection = tmp_path/'inspection.json'
    inspection.write_text(json.dumps({**identity, 'histories': {name: {'samples': values} for name,values in engine.rows.items()},
        'history_labels': labels, 'history_labels_ref': str(label_ref)}), encoding='utf-8')
    provenance = tmp_path/'old-compute.json'; provenance.write_text('{"kind":"synthetic_test"}', encoding='utf-8')
    assembly=tmp_path/'assembly.json'
    assembly.write_text(json.dumps({'dimension':'2d','identity':{'official_name':'Floaters','bucket':'HiddenPlots','kind':'synthetic'},
        'camera':{'dimension':'2d'},'items':[{'identity':{'index':i,'family':family},'mode':family,'map':{},'display':{},'settings':{}}
                                          for i,family in enumerate(['wall','ball'],1)]}),encoding='utf-8')
    plan = manifest.register_granular_import(checkpoint_path=str(source), source_branch='biaxial', work_dir=str(tmp_path/'runs'),
        assembly_path=str(assembly), restore_receipt=str(restore), inspection_ref=str(inspection), historical_provenance_ref=str(provenance))
    return engine, plan


def test_source_registration_has_branch_specific_meanings():
    biaxial, unload = adapter.monitor_bindings('biaxial'), adapter.monitor_bindings('load_unload')
    assert biaxial['granular.strain.xx']['history_name'] == '51'
    assert unload['granular.strain.xx']['history_name'] == '52'
    assert biaxial['granular.strain.yy']['history_name'] == '52'
    assert unload['granular.strain.yy']['history_name'] == '51'


def test_project_template_is_an_exact_isolated_copy(imported):
    engine, plan = imported
    copy = Path(plan['official_project'])
    assert copy.parent == Path(plan['run_dir'])
    assert copy.read_bytes() == Path(plan['official_project_origin']).read_bytes()
    assert plan['project_copy_sha256'] == manifest.digest(copy)
    assert plan['plot_context']['source_plot']['source'] == str(copy)
    assert engine.commands == []


def test_import_is_honest_read_only_provenance_and_capability_routing(imported):
    engine, plan = imported
    result = adapter.certify_import(engine, plan)
    path, receipt = manifest.completed_checkpoint(plan)
    assert result['origin'] == 'existing_checkpoint' and not result['solve_or_cycle_submitted']
    assert path.name == 'import-receipt.json' and receipt['validated_import']
    assert not (Path(plan['run_dir'])/'solve-receipt.json').exists()
    assert receipt['after']['cycle'] == 20 and len(receipt['after']['walls']) == 4
    assert engine.commands == []
    selected = capabilities.select(plan, ['granular.wall.stress_xx', 'granular.wall.stress_yy'])
    assert [capabilities.observe(engine, cap)['binding']['history_name'] for cap in selected.values()] == ['41', '42']


@pytest.mark.parametrize('failure', ['pid', 'label', 'branch'])
def test_import_rejects_wrong_restore_history_label_or_strain_branch(imported, failure):
    engine, plan = imported
    if failure == 'pid':
        path=Path(plan['restore_receipt']); data=json.loads(path.read_text()); data['response']['structuredContent']['data']['bridge_instance']['pid']=-1
        path.write_text(json.dumps(data), encoding='utf-8')
    elif failure == 'label':
        path=Path(plan['inspection_ref']); data=json.loads(path.read_text()); data['history_labels']['51']='weyy'
        path.write_text(json.dumps(data), encoding='utf-8')
    else:
        plan['source_branch']='load_unload'; plan['monitor_bindings']=adapter.monitor_bindings('load_unload')
    with pytest.raises(ValueError):
        adapter.certify_import(engine, plan)
    assert engine.commands == []


def test_imported_free_render_uses_same_registry_without_solve_receipt(imported, monkeypatch):
    engine, plan = imported
    adapter.certify_import(engine, plan)
    monkeypatch.setitem(__import__('sys').modules, 'itasca', engine)
    monkeypatch.setattr(module_engine, '_live', lambda *args, **kwargs: {'visible': True})
    from itasca_personal import gui_plot
    monkeypatch.setattr(gui_plot, 'present_engine_plot', lambda it,name,*args,**kwargs: {'visible': True, 'name': name})
    spec = _composition_spec()
    _, config = manifest.register_composition(plan['plan_id'], spec)
    preview = case_workflow.preflight(entry_script=config['entry_script'], reserve_hops=False)
    assert preview['module_phase'] == 'render' and preview['reservations'][0]['hop'] == 1
    module_engine.execute(plan['plan_path'], 'render', config['config_path'])
    receipt=manifest.read_json(Path(config['receipt_path']))
    assert receipt['state']=='completed' and receipt['state_unchanged']
    compiled=manifest.read_json(Path(config['directory'])/'render-plot-compiled.json')
    bindings=compiled['curve_bindings']
    assert bindings[0]['item_index']==bindings[1]['item_index']
    assert not any(text.startswith(('model cycle', 'model solve', 'history purge')) for text in engine.commands)
    assert not (Path(plan['run_dir'])/'solve-receipt.json').exists()


@pytest.mark.parametrize('native_file, expected', [
    ('it20-fixed.p2dat', 'passed'), ('it20-rejected.p2dat', 'failed'), (None, 'unknown')])
def test_render_execute_checks_real_exports_without_failing_completed_task(imported, monkeypatch, native_file, expected):
    """Real production execute/compiler/checker; engine is a command sink only."""
    from itasca_personal import gui_plot, native_plot_verification
    import sys

    engine, plan = imported
    adapter.certify_import(engine, plan)
    monkeypatch.setitem(sys.modules, 'itasca', engine)
    monkeypatch.setattr(module_engine, '_live', lambda *args, **kwargs: {'visible': True})
    monkeypatch.setattr(gui_plot, 'present_engine_plot', lambda it, name, *args, **kwargs: {'visible': True, 'name': name})
    fixture_root = Path(__file__).parent / 'fixtures/native_plot'
    spec = json.loads((fixture_root / 'it20-input.json').read_text(encoding='utf-8'))['request']
    _, config = manifest.register_composition(plan['plan_id'], spec)
    original_command = engine.command
    exports = []

    def command(text):
        original_command(text)
        if 'export datafile filename ' in text:
            target = Path(text.split("filename '", 1)[1].split("'", 1)[0])
            if native_file:
                shutil.copyfile(fixture_root / native_file, target)
            exports.append(target)
            # Deliberately unrelated compiler metadata cannot become expected.
            compiled_path = target.parent / 'render-plot-compiled.json'
            compiled = json.loads(compiled_path.read_text(encoding='utf-8'))
            compiled['quantity_map'] = [{'not_an_expectation': 'wrong compiler metadata'}]
            compiled['commands'] = []
            compiled_path.write_text(json.dumps(compiled), encoding='utf-8')

    engine.command = command
    real_checker = native_plot_verification.verify_native_plot
    calls = []

    def checker(request, context, native_text):
        assert exports and exports[0].is_file()  # the normal export ran first
        calls.append((request, context['bindings']))
        return real_checker(request, context, native_text)

    monkeypatch.setattr(native_plot_verification, 'verify_native_plot', checker)
    module_engine.execute(plan['plan_path'], 'render', config['config_path'])
    receipt = manifest.read_json(Path(config['receipt_path']))
    assert receipt['state'] == 'completed' and receipt['state_unchanged'] is True
    assert receipt['artifact_verification']['status'] == expected
    assert len(calls) == 1
    assert receipt['artifact_verification']['evidence_binding']['request_id'] == config['request_id']
    assert receipt['artifact_verification']['evidence_binding']['generation'] == config['checkpoint_sha256']
    assert not any(c.startswith(('model cycle', 'model solve', 'history purge')) for c in engine.commands)
    entry = Path(config['entry_script']).read_text(encoding='utf-8')
    assert 'reload(native_plot_verification)' in entry and 'reload(plot_style_contract)' in entry
    assert any(name.endswith('native_plot_verification.py') for name in config['pins'])
    assert any(name.endswith('plot_style_contract.py') for name in config['pins'])


def test_review_repair_preserves_completed_render_and_original_budget(imported, monkeypatch, tmp_path):
    engine, plan = imported
    adapter.certify_import(engine, plan)
    monkeypatch.setitem(__import__('sys').modules, 'itasca', engine)
    monkeypatch.setattr(module_engine, '_live', lambda *args, **kwargs: {'visible': True})
    from itasca_personal import gui_plot
    monkeypatch.setattr(gui_plot, 'present_engine_plot', lambda it,name,*args,**kwargs: {'visible': True, 'name': name})
    spec=_composition_spec()
    _,config=manifest.register_composition(plan['plan_id'],spec)
    admission=case_workflow.preflight(entry_script=config['entry_script'])
    second=case_workflow.preflight(entry_script=config['entry_script'])['reservations'][0]
    module_engine.execute(plan['plan_path'],'render',config['config_path'])
    job=tmp_path/'reviewed-job.json'
    job.write_text(json.dumps({'state':'completed','result_completed':True,'task_id':'review-rejected',
        'steps':{'status':{'status':'completed'}},'case_workflow':admission}),encoding='utf-8')
    approval=tmp_path/'explicit-approval.txt';approval.write_text('Explicit one-time repair',encoding='utf-8')
    review=tmp_path/'native-review.txt';review.write_text('Native export contains duplicate series',encoding='utf-8')
    args=dict(authorization_ref=str(approval),failed_job_receipt=str(job),reason='Fix native duplicate series',
              request_id=config['request_id'],rejected_task_id='review-rejected')
    with pytest.raises(manifest.ModuleError,match='explicitly reviewed'):
        manifest.authorize_render_variant_repair(plan['plan_id'],None,**args)
    original=Path(config['config_path']).read_bytes()
    binding=manifest.authorize_render_variant_repair(plan['plan_id'],None,review_ref=str(review),**args)
    assert Path(config['config_path']).read_bytes()==original
    assert (Path(binding['archive'])/'variant.json').read_bytes()==original
    assert binding['rejected_outcome']=='completed_render_rejected_by_review'
    assert 'failed_task_id' not in binding
    preview=case_workflow.preflight(entry_script=config['entry_script'],reserve_hops=False)['reservations'][0]
    assert preview['hop']==3 and preview['generation']==second['generation']
    third=case_workflow.preflight(entry_script=config['entry_script'])['reservations'][0]
    assert third['rejected_task_id']=='review-rejected'
    with pytest.raises(case_workflow.WorkflowError,match='TTL=2'):
        case_workflow.preflight(entry_script=config['entry_script'])
