import json
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
import pytest
import httpx
from sqlalchemy import select
from backend import db, storage
from backend.admin_auth import create_admin
from backend.credential_import import import_deepseek
from backend.live_pilot import PilotClient, PilotDenied, reservation, report, PinnedTransport
from backend.models_live import LiveBudget, LiveCall
from backend.models_jobs import Job
from time import time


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


def test_three_acceptance_trials_keep_cumulative_budget(live_ready):
    from pathlib import Path
    from backend.live_acceptance import run, prepare, payload_for
    protocol=json.loads(Path('docs/evidence/stage09-acceptance-input.json').read_text(encoding='utf-8'))
    reference=json.loads(Path('docs/evidence/stage09-reference.json').read_text(encoding='utf-8'))
    calls=[]
    events=[{'id':v['id'],'scores':[5]*5,'summary':v['title'][:90],'facts':[f['id'] for f in v['facts']]} for v in protocol['candidates'][:5]]
    def mock(request):
        calls.append(json.loads(request.content))
        return httpx.Response(200,json={'id':'fixture-'+str(len(calls)),'model':'deepseek-flash',
            'choices':[{'message':{'content':json.dumps({'events':events})},'finish_reason':'stop'}],
            'usage':{'prompt_tokens':100,'completion_tokens':100}})
    with db.Sessions.begin() as d:
        d.get(LiveBudget,1).charged_micro=2232;d.get(LiveBudget,1).sealed=True
    with pytest.raises(PilotDenied):prepare(protocol,reference)
    client=PilotClient(authorized=True,transport=httpx.MockTransport(mock))
    with pytest.raises(PilotDenied):client.request('/chat/completions',payload_for(protocol),acceptance_slot=1)
    result=run(protocol,reference,authorized=True,client=client)
    assert len(calls)==3 and calls[0]==calls[1]==calls[2]
    assert result['spend']['upper_cost_usd']==0.002682 and result['spend']['sealed']
    assert all(t['metrics']['candidate_recall']==1 and t['metrics']['fact_id_recall']==1 for t in result['trials'])
    assert run(protocol,reference,authorized=True,client=client)==result and len(calls)==3
    with pytest.raises(PilotDenied):client.request('/chat/completions',payload_for(protocol),acceptance_slot=4)
    with pytest.raises(PilotDenied):client.request('/chat/completions',{**payload_for(protocol),'max_tokens':1499},acceptance_slot=1)
    with pytest.raises(PilotDenied):prepare(protocol,{**reference,'version':'tampered'},authorized=True)


def test_acceptance_preflight_cannot_reset_spend(live_ready):
    from pathlib import Path
    from backend.live_acceptance import prepare
    protocol=json.loads(Path('docs/evidence/stage09-acceptance-input.json').read_text(encoding='utf-8'))
    reference=json.loads(Path('docs/evidence/stage09-reference.json').read_text(encoding='utf-8'))
    with db.Sessions.begin() as d:
        d.get(LiveBudget,1).charged_micro=49000;d.get(LiveBudget,1).sealed=True
    with pytest.raises(PilotDenied):prepare(protocol,reference,authorized=True)
    with db.Sessions() as d:
        assert report(d)['sealed'] and report(d)['upper_cost_usd']==0.049


def test_acceptance_recovers_ready_responses_without_repaying(live_ready):
    from pathlib import Path
    from backend.live_acceptance import run
    protocol=json.loads(Path('docs/evidence/stage09-acceptance-input.json').read_text(encoding='utf-8'))
    reference=json.loads(Path('docs/evidence/stage09-reference.json').read_text(encoding='utf-8'))
    events=[{'id':v['id'],'scores':[5]*5,'summary':v['title'][:90],'facts':[f['id'] for f in v['facts']]} for v in protocol['candidates'][:5]]
    calls=[]
    def mock(request):
        calls.append(request)
        answer={'events':events}
        if len(calls)==2:answer['type']='json_object'
        if len(calls)==3:answer.update(type='json_object',version=protocol['version'])
        return httpx.Response(200,json={'choices':[{'message':{'content':json.dumps(answer)},'finish_reason':'stop'}],
            'usage':{'prompt_tokens':100,'completion_tokens':100}})
    result=run(protocol,reference,authorized=True,client=PilotClient(authorized=True,transport=httpx.MockTransport(mock)))
    assert len(calls)==3 and result['trials'][1]['metrics']['schema_metadata_normalized'] is True
    assert result['spend']['sealed']
    assert run(protocol,reference,authorized=True,resume_remaining=True,client=PilotClient(authorized=True,transport=httpx.MockTransport(mock)))==result
    assert len(calls)==3


def test_followup_preserves_first_campaign_and_total(live_ready):
    from pathlib import Path
    from backend.live_acceptance import run,payload_for
    from backend.models import Setting
    protocol=json.loads(Path('docs/evidence/stage09-acceptance-input.json').read_text(encoding='utf-8'))
    reference=json.loads(Path('docs/evidence/stage09-reference.json').read_text(encoding='utf-8'))
    calls=[]
    events=[{'id':v['id'],'scores':[5]*5,'summary':v['title'][:90],'facts':[f['id'] for f in v['facts']]} for v in protocol['candidates'][:5]]
    def mock(request):
        calls.append(json.loads(request.content))
        return httpx.Response(200,json={'id':'fixture-'+str(len(calls)),
            'choices':[{'message':{'content':json.dumps({'events':events})},'finish_reason':'stop'}],
            'usage':{'prompt_tokens':100,'completion_tokens':100}})
    cli=PilotClient(authorized=True,transport=httpx.MockTransport(mock))
    first=run(protocol,reference,authorized=True,client=cli)
    p4={**protocol,'version':'stage09-acceptance-v4'};r4={**reference,'version':p4['version']}
    second=run(p4,r4,authorized=True,client=cli)
    assert len(calls)==6 and calls[3]==calls[4]==calls[5] and calls[3]['temperature']==0
    assert 'temperature' not in calls[0]
    assert second['spend']['upper_cost_usd']==0.0009 and second['spend']['sealed']
    assert run(protocol,reference,authorized=True,client=cli)==first and len(calls)==6
    with db.Sessions() as d:
        assert d.get(Setting,'live_acceptance_results') and d.get(Setting,'live_acceptance_results_v4')


def test_resume_reuses_completed_cells_after_validation_failure(live_ready,monkeypatch):
    from pathlib import Path
    from backend import live_acceptance
    protocol=json.loads(Path('docs/evidence/stage09-acceptance-input.json').read_text(encoding='utf-8'))
    reference=json.loads(Path('docs/evidence/stage09-reference.json').read_text(encoding='utf-8'))
    events=[{'id':v['id'],'scores':[5]*5,'summary':v['title'][:90],'facts':[f['id'] for f in v['facts']]} for v in protocol['candidates'][:5]]
    calls=[]
    def mock(request):
        calls.append(request)
        return httpx.Response(200,json={'choices':[{'message':{'content':json.dumps({'events':events})},'finish_reason':'stop'}],
            'usage':{'prompt_tokens':100,'completion_tokens':100}})
    cli=PilotClient(authorized=True,transport=httpx.MockTransport(mock))
    original=live_acceptance.evaluate
    def broken(*args):
        if len(calls)==2:raise PilotDenied('fixture validator failure')
        return original(*args)
    monkeypatch.setattr(live_acceptance,'evaluate',broken)
    with pytest.raises(PilotDenied):live_acceptance.run(protocol,reference,authorized=True,client=cli)
    assert len(calls)==2
    with db.Sessions() as d:assert report(d)['sealed']
    monkeypatch.setattr(live_acceptance,'evaluate',original)
    result=live_acceptance.run(protocol,reference,authorized=True,resume_remaining=True,client=cli)
    assert len(calls)==3 and result['spend']['sealed'] and len(result['trials'])==3


def test_acceptance_publish_preserves_archive_and_reuses_files(live_ready,monkeypatch):
    from pathlib import Path
    from backend.live_acceptance import run,publish
    from backend import live_batch
    from backend.models import Setting
    monkeypatch.setattr(live_batch,'template_for',lambda d:'temporary-v1')
    protocol=json.loads(Path('docs/evidence/stage09-acceptance-v4-input.json').read_text(encoding='utf-8'))
    reference=json.loads(Path('docs/evidence/stage09-reference-v4.json').read_text(encoding='utf-8'))
    events=[{'id':v['id'],'scores':[5]*5,'summary':v['title'][:90],'facts':[f['id'] for f in v['facts']]} for v in protocol['candidates'][:5]]
    def mock(request):return httpx.Response(200,json={'choices':[{'message':{'content':json.dumps({'events':events})},'finish_reason':'stop'}],
            'usage':{'prompt_tokens':100,'completion_tokens':100}})
    with db.Sessions.begin() as d:
        d.add(Setting(key='live_pilot_news',value={'items':[{'id':'previous'}]}))
        d.add(Setting(key='live_pilot_exports',value={'items':[]}))
    run(protocol,reference,authorized=True,client=PilotClient(authorized=True,transport=httpx.MockTransport(mock)))
    before=None
    with db.Sessions() as d:before=report(d)
    first=publish(protocol)
    assert len(first)==2 and publish(protocol)==first
    with db.Sessions() as d:
        assert report(d)==before
        assert d.get(Setting,'live_pilot_archive_before_v4').value['live_pilot_news']['items']==[{'id':'previous'}]
        assert len(d.get(Setting,'live_pilot_news').value['items'])==5
    with pytest.raises(PilotDenied):publish({**protocol,'period':['1900-01-01','1900-01-02']})

    with db.Sessions.begin() as d:
        value=json.loads(json.dumps(d.get(Setting,'live_acceptance_results_v4').value))
        value['trials'][0]['metrics']['duplicate_count']=1
        d.get(Setting,'live_acceptance_results_v4').value=value
    with pytest.raises(PilotDenied):publish(protocol)
    with db.Sessions() as d:assert report(d)==before



def test_backup_contains_prior_and_current_live_exports(live_ready):
    from backend.backups import build_backup,read_backup
    from backend.models import Setting
    from zipfile import ZipFile
    old={kind:storage.store_blob(('previous-'+kind).encode(),'exports',kind) for kind in ('html','pptx')}
    current={kind:storage.store_blob(('current-'+kind).encode(),'exports',kind) for kind in ('html','pptx')}
    with db.Sessions.begin() as d:
        d.add(Setting(key='live_pilot_exports',value={'items':[current]}))
        d.add(Setting(key='live_pilot_archive_before_v4',value={'live_pilot_exports':{'items':[old]}}))
        d.get(LiveBudget,1).charged_micro=7312;d.get(LiveBudget,1).sealed=True
    with db.Sessions() as d:identifier=build_backup(d);before=report(d)
    with ZipFile(storage.blob_path(identifier,'backups','zip')) as z:
        for version in (old,current):
            for kind,checksum in version.items():assert z.read('exports/'+checksum+'.'+kind)
        assert b'fixture-pilot-key' not in z.read('database.json') and b'encrypted_secret' not in z.read('database.json')
    read_backup(identifier)
    with db.Sessions() as d:assert report(d)==before


def test_manual_run_budget_blocks_request_before_provider(live_ready):
    called=[]
    with db.Sessions.begin() as d:
        budget=d.get(LiveBudget,1);budget.charged_micro=50_000;budget.sealed=False
    client=PilotClient(authorized=True,transport=httpx.MockTransport(lambda request: called.append(request) or httpx.Response(200,json={})),
        budget_limit_micro=50_749,kind_prefix='manual')
    with pytest.raises(PilotDenied,match=r"\$0\.50"):
        client.request('/v1/tools/search',{'query':'fixture query','count':1,'need_content':False})
    assert not called
    with db.Sessions() as d:
        assert d.get(LiveBudget,1).charged_micro==50_000


def test_safe_connect_retry_and_admin_diagnostics(live_ready,monkeypatch):
    from backend.models import Setting
    monkeypatch.setattr('backend.live_pilot.sleep',lambda _:None)
    attempts=[]
    def mock(request):
        attempts.append(request)
        if len(attempts)<3:raise httpx.ConnectTimeout('fixture-pilot-key must never be recorded')
        return httpx.Response(200,json={'content':'2026-11-18 Fixture'})
    client=PilotClient(authorized=True,transport=httpx.MockTransport(mock))
    result=client.request('/v1/tools/fetch',{'url':'https://www.cbr.ru/fixture'})
    assert client.request('/v1/tools/fetch',{'url':'https://www.cbr.ru/fixture'})==result and len(attempts)==3
    with db.Sessions() as d:
        assert d.get(LiveBudget,1).charged_micro==750
        diagnostics=list(d.scalars(select(Setting).where(Setting.key.startswith('live_diagnostic:'))))
        assert diagnostics[0].value['exception_type']=='ConnectTimeout'
        assert 'fixture-pilot-key' not in json.dumps(diagnostics[0].value)


def test_http_failure_keeps_reserve_and_not_repaid(live_ready):
    calls=[]
    def mock(request):calls.append(request);return httpx.Response(503,text='fixture-pilot-key secret body')
    client=PilotClient(authorized=True,transport=httpx.MockTransport(mock),budget_limit_micro=500000)
    from backend.models import Setting
    for _ in range(2):
        with pytest.raises(PilotDenied):client.request('/v1/tools/fetch',{'url':'https://www.cbr.ru/failure'})
    assert len(calls)==1
    with db.Sessions() as d:
        assert d.get(LiveBudget,1).charged_micro==750
        diagnostic=d.scalar(select(Setting).where(Setting.key.startswith('live_diagnostic:'))).value
        assert diagnostic['http_status']==503 and diagnostic['retry_safe'] is False
        assert 'fixture-pilot-key' not in json.dumps(diagnostic)


def test_legacy_unknown_diagnostic_is_explicit(live_ready):
    with db.Sessions.begin() as d:
        d.add(LiveCall(id='fixture-legacy',kind='manual:fetch',status='uncertain',reserved_micro=750,charged_micro=750,created=0,result={},usage={}))
    with db.Sessions() as d:
        call=next(c for c in report(d)['calls'] if c['id']=='fixture-legacy')
        assert call['diagnostic']['exception_type']=='NotRecorded'
        assert call['diagnostic']['http_status'] is None


def test_parallel_manual_jobs_have_independent_call_ids_and_budgets(live_ready):
    calls=[]
    barrier=Barrier(2)
    def mock(request):
        calls.append(json.loads(request.content))
        barrier.wait(timeout=5)
        return httpx.Response(200,json={'results':[]})
    with db.Sessions.begin() as d:
        base=dict(dataset='DEMO',kind='manual_refresh',paid=True,status='running',stage='collecting',
            created=time(),updated=time(),payload={'date_from':'2026-11-01','date_to':'2026-11-28'},
            counts={},result={},errors=[])
        d.add(Job(id='parallel-a',idempotency_key='parallel-a',checkpoint={'spent_micro':0},**base))
        d.add(Job(id='parallel-b',idempotency_key='parallel-b',checkpoint={'spent_micro':0},**base))
        d.add(LiveCall(id='unrelated-reserve',kind='manual:fetch',status='reserved',reserved_micro=750,
            charged_micro=750,created=time(),result={},usage={}))
        d.get(LiveBudget,1).charged_micro=750
    transport=httpx.MockTransport(mock)
    first=PilotClient(authorized=True,transport=transport,kind_prefix='manual',job_id='parallel-a',run_limit_micro=750)
    second=PilotClient(authorized=True,transport=transport,kind_prefix='manual',job_id='parallel-b',run_limit_micro=750)
    with ThreadPoolExecutor(max_workers=2) as pool:
        futures=[pool.submit(first.request,'/v1/tools/search',{'query':'первый независимый запуск','count':1,'need_content':False}),
            pool.submit(second.request,'/v1/tools/search',{'query':'второй независимый запуск','count':1,'need_content':False})]
        assert [future.result(timeout=10) for future in futures]==[{'results':[]},{'results':[]}]
    with pytest.raises(PilotDenied,match=r'\$0\.50'):
        first.request('/v1/tools/search',{'query':'сверх лимита первой задачи','count':1,'need_content':False})
    assert len(calls)==2
    with db.Sessions() as d:
        assert d.get(Job,'parallel-a').checkpoint['spent_micro']==750
        assert d.get(Job,'parallel-b').checkpoint['spent_micro']==750
        calls_in_db=list(d.scalars(select(LiveCall).where(LiveCall.id!='unrelated-reserve')))
        assert len(calls_in_db)==2 and calls_in_db[0].id!=calls_in_db[1].id
        assert d.get(LiveBudget,1).charged_micro==2250
