"""IT27 layout/binding regressions. Native fixture is the accepted IT26 export."""
import copy
from pathlib import Path
import pytest
from itasca_personal import softbonded_plot as plot, softbonded_runtime as runtime
from itasca_personal.native_plot_layout import panel_regions
from itasca_personal.native_plot_verification import verify_native_plot
from tests.test_softbonded_runtime import engine, plan, plot_fixture

NATIVE = (Path(__file__).parent / 'fixtures/native_plot/it26-softbonded.p3dat').read_text(encoding='utf-8-sig')
SOURCE, CHART = NATIVE.split('plot item create chart-history', 1)

def fixture(engine, plan, columns=1):
    request, context = plot_fixture(engine, plan)
    context['source_native'] = SOURCE
    context['reviewed_source_native'] = SOURCE
    context['assembly']['native_item_kinds'] = [{}]*5 + [{'payload_keys':['Axes']}]
    request['layout'] = dict(kind='native_3d_bands',columns=columns,model_projection='preserve_source')
    request['panels'] = []
    for i in range(columns*2):
        axis = ('xx','yy','zz')[i%3]
        request['panels'].append(dict(id=f'p{i}',curves=[dict(id=f'c{i}',x='softbonded.strain.'+axis,y='softbonded.stress.'+axis,label=axis,
            x_sign='tension_positive',y_sign='tension_positive')]))
    return request, context

@pytest.mark.parametrize('columns',[1,2])
def test_bindings_and_layout_are_independent(engine,plan,columns):
    req, ctx = fixture(engine,plan,columns)
    compiled = plot.compile_composition(req,ctx)
    assert len(compiled['panels']) == columns*2
    creates = [s for s in compiled['commands'] if 'item create chart-history' in s]
    assert "history 's_xx'" in creates[0] and "vs 'e_xx'" in creates[0]
    assert "history 's_yy'" in creates[1] and "vs 'e_yy'" in creates[1]
    before = [p['native_percent'] for p in compiled['panels']]
    req['panels'][0]['curves'][0].update(x='softbonded.stress.yy',y='softbonded.strain.zz')
    changed = plot.compile_composition(req,ctx)
    assert before == [p['native_percent'] for p in changed['panels']]
    assert any("history 'e_zz'" in s and "vs 's_yy'" in s for s in changed['commands'])
    assert changed['panels'][0]['x_label'].startswith('Y向正应力')
    assert changed['panels'][0]['y_label'].startswith('Z向应变')

def test_multi_history_creation_and_visible_legend(engine,plan):
    req,ctx=fixture(engine,plan)
    req['panels'][0]['curves'].append(dict(id='extra',x='softbonded.strain.xx',y='softbonded.stress.zz',label='ZZ',
        x_sign='tension_positive',y_sign='tension_positive'))
    commands=plot.compile_composition(req,ctx)['commands']
    assert any("history 's_xx'" in s and "history 's_zz'" in s for s in commands)
    assert any('item modify 7 legend active on' in s for s in commands)
    assert not any('item modify 7 history' in s for s in commands)

@pytest.mark.parametrize('bad',['x','unit','sign','duplicate','source_screen'])
def test_incompatible_multicurves_rejected(engine,plan,bad):
    req,ctx=fixture(engine,plan)
    extra=dict(id='extra',x='softbonded.strain.xx',y='softbonded.stress.zz')
    req['panels'][0]['curves'].append(extra)
    if bad=='x': extra['x']='softbonded.strain.yy'
    if bad=='unit': extra['y']='softbonded.strain.zz'
    if bad=='sign': extra['y_sign']='compression_positive'
    if bad=='duplicate': extra['y']='softbonded.stress.xx'
    if bad=='source_screen': ctx['source_native']=SOURCE.replace('screen 10 10','screen 11 10')
    with pytest.raises(ValueError): plot.compile_composition(req,ctx)

@pytest.mark.parametrize('regions',[[[4,80,92,17]],[[4,80,92,25],[4,3,92,19]],[[4,70,92,17],[4,3,92,19]],[[4,80,92,17],[4,20,92,19]]])
def test_invalid_regions_rejected(regions):
    with pytest.raises(ValueError): panel_regions(dict(kind='native_3d_bands',columns=1,model_projection='preserve_source',regions=regions),['a','b'])

def test_duplicate_and_overlapping_slots():
    layout=dict(kind='native_3d_bands',columns=2,model_projection='preserve_source')
    with pytest.raises(ValueError): panel_regions(layout,['a','a','c','d'])
    layout['regions']=[[4,80,44,17],[30,80,44,17],[4,3,44,19],[52,3,44,19]]
    with pytest.raises(ValueError): panel_regions(layout,['a','b','c','d'])

@pytest.mark.parametrize('old,new', [('magnification 1','magnification 2'),('scale (1,1,1)','scale (2,1,1)')])
def test_live_source_drift_cannot_self_certify(engine,plan,old,new):
    req,ctx=fixture(engine,plan)
    ctx['source_native']=SOURCE.replace(old,new,1)
    with pytest.raises(ValueError,match='authenticated native baseline'):
        plot.compile_composition(req,ctx)

def test_only_automatic_contact_cache_can_differ(engine,plan):
    req,ctx=fixture(engine,plan)
    ctx['source_native']=SOURCE.replace('radius-factor target 0.01 value 1 automatic','radius-factor target 0.01 value 0.3897953227859264 automatic',1)
    assert plot.compile_composition(req,ctx)['panels']
    ctx['source_native']=ctx['source_native'].replace('radius-factor target 0.01','radius-factor target 0.02',1)
    with pytest.raises(ValueError): plot.compile_composition(req,ctx)

def test_native_each_panel_rectangle_and_source_properties(engine,plan):
    req,ctx=fixture(engine,plan)
    # Measured export grammar and fixed independent expected slots.
    template='plot item create chart-history'+CHART
    first=template.replace("'s_zz'", "'s_xx'").replace('"s_zz"','"s_xx"').replace("'e_zz'","'e_xx'").replace('10 MPa 围压：轴向应力','xx').replace('position 4 76 size 66 16','position 4 80 size 92 13')
    second=first.replace('s_xx','s_yy').replace('e_xx','e_yy').replace('alias "xx"','alias "yy"').replace('position 4 80 size 92 13','position 4 3 size 92 15')
    native=SOURCE.replace('screen 10 10','screen 10 40')+first+second
    assert verify_native_plot(req,ctx,native)['status']=='passed'
    for old,new,key in [('position 4 3','position 5 3','chart_rectangle'),('scale (1,1,1)','scale (2,1,1)','native_model_and_camera'),('screen 10 40','screen 10 41','native_model_and_camera'),('magnification 1','magnification 2','native_model_and_camera')]:
        report=verify_native_plot(req,ctx,native.replace(old,new,1))
        assert report['status']=='failed'
        assert any(c['check_id']==key and c['status']=='failed' for c in report['checks'])

@pytest.mark.parametrize('bad',['state','pid','instance'])
def test_reuse_mismatch_rejects_without_fallback(bad):
    current={'cycle':20,'histories':{'s':[[1,2]]}}
    checkpoint={'after':copy.deepcopy(current),'tracked_restore_proof':{'engine_pid':123,'instance_id':'own'}}
    runtime.validate_reuse(current,checkpoint,123,'own')
    if bad=='state': current['histories']['s'][0][1]=3
    with pytest.raises(ValueError,match='no restore fallback'):
        runtime.validate_reuse(current,checkpoint,124 if bad=='pid' else 123,'foreign' if bad=='instance' else 'own')

def test_render_resolves_effective_frozen_request_before_engine_commands(monkeypatch):
    import sys, types
    from itasca_personal import module_manifest as manifest
    monkeypatch.setitem(sys.modules,'itasca',types.SimpleNamespace())
    monkeypatch.setattr(manifest,'read_json',lambda path:{'request_id':'registered'})
    seen=[]
    def load(plan_id,request_id):
        seen.append((plan_id,request_id))
        raise ValueError('effective repair metadata checked')
    monkeypatch.setattr(manifest,'load_composition',load)
    with pytest.raises(ValueError,match='effective repair metadata checked'):
        runtime.execute({'plan_id':'own'},'render','frozen.json')
    assert seen==[('own','registered')]
