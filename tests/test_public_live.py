from source_http_helper import FakeSourceHttp
import json
from datetime import date
import pytest
from sqlalchemy import select
from backend import db
from backend.models import Setting,Event
from backend.models_live import LiveBudget


def example():
    return {'id':'fixture-live-event','mode':'LIVE','topic':'competitors','title':'Тест проекции реальных данных',
        'summary':'Синтетическое событие только изолированного теста.','publication_date':'2026-11-18','version':1,'score':65,'status':'published',
        'products':[],'important':False,'calendar':None,'comparison':None,
        'evidence':[{'id':'fixture','url':'https://example.org/news','name':'Fixture','date':'2026-11-18','claim':'Fixture'}],
        'analysis':{'conclusion':'Fixture'}}


def test_live_projection_routes_search_export_without_demo_mix(client,monkeypatch):
    from backend import search,live_batch,exports
    from backend.public_data import dataset
    monkeypatch.setattr(search,'embed_rank',lambda *a:(False,[]))
    monkeypatch.setattr(exports,'template_for',lambda d:'temporary-v1')
    with db.Sessions.begin() as d:d.add(Setting(key='live_pilot_news',value={'items':[example()]}))
    data=client.get('/api/news').json()
    assert data['total']==1 and data['items'][0]['mode']=='LIVE'
    assert data['counts']['competitors']==1
    assert client.get('/api/news/fixture-live-event').status_code==200
    assert client.get('/api/competitors').json()['items'][0]['id']=='fixture-live-event'
    assert any(i['section_url']=='https://example.org/news' for i in client.get('/api/sources').json()['items'])
    result=client.post('/api/search',json={'query':'проекции','date_from':'2026-11-01','date_to':'2026-11-19'}).json()
    assert len(result['items'])==1 and result['mode']=='LIVE'
    with db.Sessions() as d:
        row=d.get(Event,'fixture-live-event');version=row.version
        assert dataset(d)=='LIVE' and d.get(Event,'fixture-live-event').version==version
        record=exports.snapshot_for(d,{'date_from':'2026-11-01','date_to':'2026-11-19','topics':['competitors'],'max_events':10,'detail':'brief'})
        assert record.dataset=='LIVE' and len(record.snapshot['events'])==1
        assert record.snapshot['events'][0]['id']=='fixture-live-event'
    assert client.get('/api/status').json()['paid_enabled'] is False


def test_manual_launch_confirmation_origin_and_demoperiod(client,monkeypatch):
    from backend import collection_api,manual_live
    launches=[]
    monkeypatch.setattr(manual_live,'enqueue_manual',lambda a,b,idempotency_key=None:launches.append((a,b,idempotency_key)) or 'fixture-paid-job')
    body={'mode':'LIVE','date_from':'2026-11-12','date_to':'2026-11-12','idempotency_key':'click-1'}
    assert client.post('/api/news/refresh',json=body).status_code==403
    headers={'Origin':'http://127.0.0.1:3000'}
    assert client.post('/api/news/refresh',json=body,headers=headers).status_code==409
    assert not launches
    response=client.post('/api/news/refresh',json={**body,'confirm_paid':True},headers=headers)
    assert response.status_code==202 and response.json()['paid'] is True
    assert launches==[(date(2026,11,12),date(2026,11,12),'click-1')]
    assert client.post('/api/news/refresh',json={**body,'date_to':'2026-11-01','confirm_paid':True},headers=headers).status_code==422


def test_paid_worker_mock_budget_and_publication(client,monkeypatch):
    from backend.manual_live import execute,publication_day
    from backend.models_jobs import Job
    from backend.models import Setting
    from backend.live_pilot import PilotDenied
    from time import time
    with db.Sessions.begin() as d:
        d.add(Setting(key='manual_paid_enabled',value={'enabled':True}))
        d.add(Setting(key='provider:deepseek',value={'encrypted_secret':'fixture-cipher-not-a-real-key'}))
        d.add(Job(id='fixture-paid',dataset='DEMO',kind='manual_refresh',idempotency_key='fixture',paid=True,status='queued',stage='queued',
            created=time(),updated=time(),payload={'date_from':'2026-11-01','date_to':'2026-11-19'},counts={},result={},errors=[],checkpoint={}))
    class Fake:
        calls=[]
        def request(self,path,payload):
            self.calls.append(path)
            if path.endswith('search'):return {'results':[{'url':'https://www.cbr.ru/fixture','title':'Тестовая публикация'}]}
            if path.endswith('fetch'):return {'title':'Тестовая публикация','content':'18 ноября 2026 года. Подтверждённый тестовый факт.'}
            return {'choices':[{'finish_reason':'stop','message':{'content':json.dumps({'topic':'law','summary':'Подтверждённый тестовый факт.','evidence_ids':['source'],'scores':[5]*5})}}]}
    fake=Fake();execute('fixture-paid',client=fake,source_http=FakeSourceHttp(fake))
    with db.Sessions() as d:
        assert d.get(LiveBudget,1).sealed is True
        assert d.get(LiveBudget,1).charged_micro==0
        assert d.get(Job,'fixture-paid').counts['saved']==1
    assert client.get('/api/news').json()['items'][0]['mode']=='LIVE'
    assert fake.calls.count('/v1/tools/search')==9
    assert publication_day('дата отсутствует') is None
    with db.Sessions() as d:
        job=d.get(Job,'fixture-paid')
        assert job.result['stop_reason']=='minimum_not_reached'
        assert fake.calls.count('/v1/tools/search')==9
        assert job.counts['found']==1 and job.counts['duplicates']>0


@pytest.mark.parametrize('stop_after,expected',[(None,30),(11,5),(1,0)])
def test_manual_limits_api_and_partial_results(client,monkeypatch,stop_after,expected):
    from backend.manual_live import execute
    from backend.models_jobs import Job
    from backend.live_pilot import PilotDenied
    from time import time
    with db.Sessions.begin() as d:
        d.add(Setting(key='manual_paid_enabled',value={'enabled':True}))
        d.add(Setting(key='provider:deepseek',value={'encrypted_secret':'fixture'}))
        d.add(Job(id='limits',dataset='DEMO',kind='manual_refresh',idempotency_key='limits',paid=True,status='queued',stage='queued',created=time(),updated=time(),payload={'date_from':'2026-11-01','date_to':'2026-11-19'},counts={},result={},errors=[],checkpoint={}))
    class Fake:
        calls=0
        searches=0
        def request(self,path,payload):
            self.calls+=1
            if stop_after and self.calls>stop_after:raise PilotDenied('Жёсткий лимит $0.50 на один запуск.')
            if path.endswith('search'):
                self.searches+=1
                return {'results':[{'url':f'https://www.cbr.ru/fixture/{self.searches}/{i}'} for i in range(5)]}
            if path.endswith('fetch'):
                self.text='Факт '+payload['url']
                return {'content':'2026-11-18 '+self.text}
            return {'choices':[{'finish_reason':'stop','message':{'content':json.dumps({'topic':'law','summary':self.text,'evidence_ids':['source'],'scores':[5]*5})}}]}
    fake=Fake();execute('limits',client=fake,source_http=FakeSourceHttp(fake))
    with db.Sessions() as d:
        job=d.get(Job,'limits');assert job.counts['saved']==expected
        assert job.counts['searches']==fake.searches
        if stop_after is None:assert fake.searches==6
        assert job.result['budget_usd']==0.5
        assert job.result['stop_reason']==('target_reached' if stop_after is None else 'budget_exhausted')
        assert d.get(LiveBudget,1).sealed
    status=client.get('/api/status').json()
    assert status['run_budget_usd']==0.5 and status['max_publications_per_run']==30
    if expected:assert client.get('/api/news').json()['total']==expected


def test_publication_metadata_conflicts_and_modified_date():
    from backend.manual_live import publication_day
    assert publication_day('<meta property="article:published_time" content="2026-11-18T10:00:00+03:00">')==date(2026,11,18)
    assert publication_day('<script type="application/ld+json">{"@type":"NewsArticle","datePublished":"2026-11-18","dateModified":"2026-11-19"}</script>')==date(2026,11,18)
    assert publication_day('<meta property="article:published_time" content="2026-11-18"><meta itemprop="datePublished" content="2026-11-19">') is None
    assert publication_day('<meta property="article:published_time" content="invalid">2026-11-18') is None


def test_manual_resume_keeps_checkpoint_budget_and_skips_completed(client):
    from backend.manual_live import execute
    from backend.models_jobs import Job
    from backend.live_pilot import PilotDenied
    from time import time
    with db.Sessions.begin() as d:
        d.add(Setting(key='manual_paid_enabled',value={'enabled':True}))
        d.add(Setting(key='provider:deepseek',value={'encrypted_secret':'fixture'}))
        d.add(Job(id='resume',dataset='DEMO',kind='manual_refresh',idempotency_key='resume',paid=True,status='queued',stage='queued',created=time(),updated=time(),payload={'date_from':'2026-11-18','date_to':'2026-11-18'},counts={},result={},errors=[],checkpoint={}))
    class Fake:
        failed=False
        fetches=[]
        def request(self,path,payload):
            if path.endswith('search'):return {'results':[{'url':'https://www.cbr.ru/a'},{'url':'https://www.cbr.ru/b'}]}
            if path.endswith('fetch'):
                self.fetches.append(payload['url'])
                if payload['url'].endswith('/b') and not self.failed:
                    self.failed=True;raise PilotDenied('PROVIDER_CONNECT_FAILED')
                self.text='Fixture '+payload['url']
                return {'content':'2026-11-18 '+self.text}
            return {'choices':[{'finish_reason':'stop','message':{'content':json.dumps({'topic':'law','summary':self.text,'evidence_ids':['source'],'scores':[5]*5})}}]}
    fake=Fake();execute('resume',client=fake,source_http=FakeSourceHttp(fake))
    with db.Sessions.begin() as d:
        job=d.get(Job,'resume');limit=job.checkpoint['budget_limit_micro']
        assert job.counts['saved']==1 and job.result['stop_reason']=='provider_error'
        assert job.payload['date_from']=='2026-11-18'
        job.status='queued'
    execute('resume',client=fake,source_http=FakeSourceHttp(fake))
    with db.Sessions() as d:
        job=d.get(Job,'resume');assert job.checkpoint['budget_limit_micro']==limit
        assert job.counts['saved']==2
    assert fake.fetches.count('https://www.cbr.ru/a')==1


def test_legacy_restart_is_manual_idempotent_and_keeps_unknown_reserve(client,monkeypatch):
    from backend import manual_live,workers
    from backend.models_jobs import Job
    from backend.models_live import LiveCall
    from time import time
    monkeypatch.setattr(manual_live,'REDIS_URL','redis://fixture')
    dispatched=[]
    monkeypatch.setattr(workers.manual_refresh,'apply_async',lambda **kw:dispatched.append(kw))
    with db.Sessions.begin() as d:
        d.add(Setting(key='manual_paid_enabled',value={'enabled':True}))
        d.add(Setting(key='provider:deepseek',value={'encrypted_secret':'fixture'}))
        d.add(Job(id='legacy',dataset='DEMO',kind='manual_refresh',idempotency_key=f'manual:{manual_live.today()}:2026-11-18:2026-11-18',paid=True,status='partial',stage='partial',created=time()-60,updated=time(),payload={},checkpoint={'budget_start_micro':0,'budget_limit_micro':500000},counts={'saved':0},result={'stop_reason':'provider_error'},errors=[]))
        d.add(LiveCall(id='old-unknown',kind='manual:fetch',status='uncertain',reserved_micro=750,charged_micro=750,created=0,result={},usage={}))
        d.get(LiveBudget,1).charged_micro=750;d.get(LiveBudget,1).sealed=True
    job=client.get('/api/jobs/legacy').json();assert job['recovery']['can_restart'] and not job['recovery']['can_resume']
    headers={'Origin':'http://127.0.0.1:3000'}
    assert client.post('/api/jobs/legacy/resume',json={'confirm_paid':True},headers=headers).status_code==409
    assert client.post('/api/jobs/legacy/restart',json={}).status_code==403
    assert client.post('/api/jobs/legacy/restart',json={},headers=headers).status_code==409
    response=client.post('/api/jobs/legacy/restart',json={'confirm_paid':True},headers=headers)
    assert response.status_code==202
    repeated=client.post('/api/jobs/legacy/restart',json={'confirm_paid':True},headers=headers)
    assert repeated.json()['job_id']==response.json()['job_id'] and len(dispatched)==1
    with db.Sessions() as d:
        assert d.get(LiveCall,'old-unknown').status=='uncertain'
        assert d.get(LiveBudget,1).charged_micro==750
        assert d.get(Job,response.json()['job_id']).payload=={'date_from':'2026-11-18','date_to':'2026-11-18'}


def test_new_full_refresh_click_creates_new_job_but_same_request_is_idempotent(client,monkeypatch):
    from backend import manual_live,workers
    from backend.models_jobs import Job
    monkeypatch.setattr(manual_live,'REDIS_URL','redis://fixture')
    dispatched=[]
    monkeypatch.setattr(workers.manual_refresh,'apply_async',lambda **kw:dispatched.append(kw))
    with db.Sessions.begin() as d:
        d.add(Setting(key='manual_paid_enabled',value={'enabled':True}))
        d.add(Setting(key='provider:deepseek',value={'encrypted_secret':'fixture'}))
    headers={'Origin':'http://127.0.0.1:3000'}
    common={'mode':'LIVE','confirm_paid':True,'date_from':'2026-11-18','date_to':'2026-11-18'}
    first=client.post('/api/news/refresh',json={**common,'idempotency_key':'button-click-1'},headers=headers)
    repeated=client.post('/api/news/refresh',json={**common,'idempotency_key':'button-click-1'},headers=headers)
    assert first.status_code==202 and repeated.json()['job_id']==first.json()['job_id']
    assert len(dispatched)==1
    with db.Sessions.begin() as d:
        old=d.get(Job,first.json()['job_id']);old.status=old.stage='partial';old.created-=31
    second=client.post('/api/news/refresh',json={**common,'idempotency_key':'button-click-2'},headers=headers)
    assert second.status_code==202 and second.json()['job_id']!=first.json()['job_id']
    assert len(dispatched)==2


def test_parallel_full_and_period_launches_are_independent(client,monkeypatch):
    from backend import manual_live,workers
    from backend.models_jobs import Job
    from backend.models_live import LiveCall
    from time import time
    monkeypatch.setattr(manual_live,'REDIS_URL','redis://fixture')
    dispatched=[]
    monkeypatch.setattr(workers.manual_refresh,'apply_async',lambda **kw:dispatched.append(kw))
    with db.Sessions.begin() as d:
        d.add(Setting(key='manual_paid_enabled',value={'enabled':True}))
        d.add(Setting(key='provider:deepseek',value={'encrypted_secret':'fixture'}))
        d.add(LiveCall(id='another-job-in-flight',kind='manual:search',status='reserved',reserved_micro=750,
            charged_micro=750,created=time(),result={},usage={}))
        d.get(LiveBudget,1).charged_micro=750
    headers={'Origin':'http://127.0.0.1:3000'}
    full=client.post('/api/news/refresh',json={'mode':'LIVE','initial_load':True,'confirm_paid':True,
        'idempotency_key':'parallel-full'},headers=headers)
    period=client.post('/api/news/refresh',json={'mode':'LIVE','date_from':'2026-11-20','date_to':'2026-11-28',
        'confirm_paid':True,'idempotency_key':'parallel-period'},headers=headers)
    assert full.status_code==202 and period.status_code==202
    assert full.json()['job_id']!=period.json()['job_id'] and len(dispatched)==2
    repeated=client.post('/api/news/refresh',json={'mode':'LIVE','date_from':'2026-11-20','date_to':'2026-11-28',
        'confirm_paid':True,'idempotency_key':'parallel-period'},headers=headers)
    assert repeated.json()['job_id']==period.json()['job_id'] and len(dispatched)==2
    first=client.get('/api/jobs/'+full.json()['job_id']).json()
    second=client.get('/api/jobs/'+period.json()['job_id']).json()
    assert first['status']==second['status']=='queued'
    assert first['run_budget_usd']==second['run_budget_usd']==0.5
    assert (first['date_from'],first['date_to'])!= (second['date_from'],second['date_to'])
    with db.Sessions() as d:
        assert len(list(d.scalars(select(Job).where(Job.status=='queued',Job.paid.is_(True)))))==2


def test_manual_worker_has_bounded_parallel_concurrency():
    from pathlib import Path
    compose=Path('compose.yaml').read_text(encoding='utf-8')
    cloud=Path('compose.codespaces.yaml').read_text(encoding='utf-8')
    assert '--pool=threads' in compose and '--concurrency=4' in compose
    assert 'manual-worker:' in cloud and 'mem_limit: 1024m' in cloud and 'cpus: 1.0' in cloud


def test_atomic_saved_checkpoint_survives_projection_failure(client,monkeypatch):
    from backend import manual_live,public_data
    from backend.models_jobs import Job
    from time import time
    with db.Sessions.begin() as d:
        d.add(Setting(key='manual_paid_enabled',value={'enabled':True}))
        d.add(Setting(key='provider:deepseek',value={'encrypted_secret':'fixture'}))
        d.add(Job(id='atomic',dataset='DEMO',kind='manual_refresh',idempotency_key='atomic',paid=True,status='queued',stage='queued',created=time(),updated=time(),payload={'date_from':'2026-11-18','date_to':'2026-11-18'},checkpoint={},counts={},result={},errors=[]))
    class Fake:
        fetches=0
        def request(self,path,payload):
            if path.endswith('search'):return {'results':[{'url':'https://www.cbr.ru/atomic'}]}
            if path.endswith('fetch'):self.fetches+=1;return {'content':'2026-11-18 Fixture fact.'}
            return {'choices':[{'finish_reason':'stop','message':{'content':json.dumps({'topic':'law','summary':'Fixture fact.','evidence_ids':['source'],'scores':[5]*5})}}]}
    fake=Fake();original=public_data.dataset
    def crash(_):raise RuntimeError('projection interrupted after saved transaction')
    monkeypatch.setattr(public_data,'dataset',crash)
    manual_live.execute('atomic',client=fake,source_http=FakeSourceHttp(fake))
    with db.Sessions.begin() as d:
        job=d.get(Job,'atomic')
        assert job.counts['saved']==1 and 'https://www.cbr.ru/atomic' in job.checkpoint['completed']
        limit=job.checkpoint['budget_limit_micro'];job.status='queued'
    monkeypatch.setattr(public_data,'dataset',original);manual_live.execute('atomic',client=fake,source_http=FakeSourceHttp(fake))
    with db.Sessions() as d:
        job=d.get(Job,'atomic');assert job.counts['saved']==1 and job.checkpoint['budget_limit_micro']==limit
    assert fake.fetches==1


def test_dates_ignore_footer_modified_and_support_typed_jsonld():
    from backend.manual_live import publication_day
    assert publication_day('<nav>2026-11-19</nav><article>Дата публикации: 18 ноября 2026 года. Факт.</article><footer>2026-11-20</footer>')==date(2026,11,18)
    assert publication_day('<script type="application/ld+json">{"@type":["Article","NewsArticle"],"datePublished":"2026-11-18","dateModified":"2026-11-20"}</script>')==date(2026,11,18)
    assert publication_day('Текст без даты публикации.<footer>2026-11-18</footer>') is None
