import json
import pytest
import httpx
from sqlalchemy import select
from backend import db, storage
from backend.admin_auth import create_admin
from backend.credential_import import import_deepseek
from backend.live_pilot import PilotClient, PilotDenied, reservation, report, PinnedTransport
from backend.models_live import LiveBudget, LiveCall


@pytest.fixture
def live_ready(client, monkeypatch, tmp_path):
    monkeypatch.setattr(storage,'DATA',tmp_path)
    with db.Sessions.begin() as d: create_admin(d,'pilot-admin','fixture-pilot-password')
    import_deepseek('fixture-pilot-key')
    return client


def payload():
    return {'model':'deepseek-flash','messages':[{'role':'user','content':'Return JSON.'}],
            'thinking':{'type':'disabled'},'max_tokens':40,'stream':False,'response_format':{'type':'json_object'}}


def test_pilot_gate_cache_budget_and_seal(live_ready):
    calls=[]
    def mock(request):
        calls.append(request)
        assert request.headers['authorization']=='Bearer fixture-pilot-key'
        return httpx.Response(200,json={'choices':[{'message':{'content':'{"ok":true}'},'finish_reason':'stop'}],
            'usage':{'prompt_tokens':20,'completion_tokens':5}})
    with pytest.raises(PilotDenied): PilotClient()
    client=PilotClient(authorized=True,transport=httpx.MockTransport(mock))
    first=client.request('/chat/completions',payload())
    assert client.request('/chat/completions',payload())==first and len(calls)==1
    with db.Sessions.begin() as d:
        state=report(d); assert 0<state['upper_cost_usd']<0.05
        d.get(LiveBudget,1).sealed=True
    assert client.request('/chat/completions',payload())==first
    with pytest.raises(PilotDenied): client.request('/chat/completions',{**payload(),'max_tokens':41})
    with db.Sessions.begin() as d:
        d.get(LiveBudget,1).sealed=False;d.get(LiveBudget,1).charged_micro=49999
    with pytest.raises(PilotDenied): client.request('/chat/completions',{**payload(),'max_tokens':41})
    assert len(calls)==1


def test_uncertain_request_never_retried(live_ready):
    calls=[]
    def timeout(request):
        calls.append(request);raise httpx.ReadTimeout('fixture: timeout')
    client=PilotClient(authorized=True,transport=httpx.MockTransport(timeout))
    with pytest.raises(PilotDenied):client.request('/chat/completions',payload())
    with pytest.raises(PilotDenied):client.request('/chat/completions',payload())
    with db.Sessions() as d:
        assert report(d)['sealed'] and report(d)['upper_cost_usd']>0
        assert d.scalar(select(LiveCall)).status=='uncertain'
    assert len(calls)==1


def test_no_public_paid_endpoint_and_schedule_off(live_ready):
    for path in ['/api/admin/live','/api/admin/live/files/'+('a'*64)+'/html']:
        assert live_ready.get(path).status_code==401
    assert live_ready.post('/api/admin/live',json={}).status_code==405
    response=live_ready.post('/api/admin/login',json={'login':'pilot-admin','password':'fixture-pilot-password'},headers={'Origin':'http://127.0.0.1:3000'})
    headers={'Origin':'http://127.0.0.1:3000','X-CSRF-Token':response.json()['csrf']}
    assert live_ready.patch('/api/admin/settings',json={'schedule_enabled':True},headers=headers).status_code==409
    assert live_ready.get('/api/admin/settings').json()['schedule_enabled'] is False
    assert live_ready.get('/api/admin/live').json()['mode']=='LIVE_PILOT'
    assert live_ready.post('/api/admin/ai/test',headers=headers).status_code==409


def test_bounded_inputs_and_dns_pin(live_ready,monkeypatch):
    from backend.live_pilot import validate_target
    for extra in [{'tools':[{'type':'deepseek_web_search'}]},{'thinking':{'type':'enabled'}},{'max_tokens':100000}]:
        with pytest.raises(PilotDenied):reservation('/chat/completions',{**payload(),**extra})
    with pytest.raises(PilotDenied):validate_target('/v1/tools/fetch',{'url':'https://127.0.0.1/x'})
    monkeypatch.setattr('socket.getaddrinfo',lambda *a,**k:[(None,None,None,None,('127.0.0.1',443))])
    with PinnedTransport() as transport,pytest.raises(PilotDenied):transport.handle_request(httpx.Request('POST','https://api.deepseek.com/chat/completions',json={}))


def test_live_export_label_and_absolute_source():
    from backend.exports import render_html,render_pptx
    from zipfile import ZipFile
    from io import BytesIO
    snapshot={'mode':'LIVE','date_from':'2026-11-01','date_to':'2026-11-19','topics':['fuel'],
              'events':[],'important':[],'detail':'brief','coverage':'Ограниченная выборка','template':'temporary-v1'}
    assert 'DEMO' not in render_html(snapshot,1,'fixture').decode()
    with ZipFile(BytesIO(render_pptx(snapshot,1,'fixture'))) as z:
        assert 'ДЕМО' not in z.read('ppt/slides/slide1.xml').decode()


def test_cached_scoring_respects_publication_threshold(client):
    from backend.models import Setting
    from backend.live_batch import reconcile_from_cache
    with db.Sessions.begin() as d:
        d.add(Setting(key='live_pilot_news',value={'items':[{'id':'fixture','score':79,'status':'published',
            'evidence':[{'id':'fixture-evidence'}],'analysis':{}}]}))
        d.add(LiveCall(id='fixture-call',kind='deepseek-flash',status='ready',reserved_micro=10,charged_micro=1,
            created=0,result={'choices':[{'message':{'content':json.dumps({'summary':'fixture','scores':[1,1,1,1,1],
                'evidence_ids':['fixture-evidence']})}}]},usage={}))
    result=reconcile_from_cache()
    assert result=={'processed':1,'published':0,'filtered':1,'new_paid_calls':0}
    with db.Sessions() as d:
        item=d.get(Setting,'live_pilot_news').value['items'][0]
        assert item['score']==10 and item['status']=='filtered'


def test_export_reuses_existing_snapshot(client,monkeypatch,tmp_path):
    from backend import live_batch
    from backend.models import Setting
    monkeypatch.setattr(storage,'DATA',tmp_path)
    monkeypatch.setattr(live_batch,'template_for',lambda _: 'temporary-v1')
    calls=[]
    def renderer(*args):calls.append(args);return b'fixture-render'
    monkeypatch.setattr(live_batch,'render_html',renderer);monkeypatch.setattr(live_batch,'render_pptx',renderer)
    with db.Sessions.begin() as d:
        d.add(Setting(key='live_pilot_news',value={'items':[{'id':'fixture','publication_date':'2026-11-09','status':'published'},
            {'id':'filtered','publication_date':'2026-11-09','status':'filtered'}]}))
    first=live_batch.export_periods([('2026-11-01','2026-11-10')])
    assert first[0]['count']==1
    assert live_batch.export_periods([('2026-11-01','2026-11-10')])==first
    assert len(calls)==2
