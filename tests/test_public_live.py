import json
from datetime import date
import pytest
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
    monkeypatch.setattr(manual_live,'enqueue_manual',lambda a,b:launches.append((a,b)) or 'fixture-paid-job')
    body={'mode':'LIVE','date_from':'2026-11-12','date_to':'2026-11-12'}
    assert client.post('/api/news/refresh',json=body).status_code==403
    headers={'Origin':'http://127.0.0.1:3000'}
    assert client.post('/api/news/refresh',json=body,headers=headers).status_code==409
    assert not launches
    response=client.post('/api/news/refresh',json={**body,'confirm_paid':True},headers=headers)
    assert response.status_code==202 and response.json()['paid'] is True
    assert launches==[(date(2026,11,12),date(2026,11,12))]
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
    fake=Fake();execute('fixture-paid',client=fake)
    with db.Sessions() as d:
        assert d.get(LiveBudget,1).sealed is True
        assert d.get(LiveBudget,1).charged_micro==0
        assert d.get(Job,'fixture-paid').counts['saved']==1
    assert client.get('/api/news').json()['items'][0]['mode']=='LIVE'
    assert fake.calls.count('/v1/tools/search')==4
    assert publication_day('дата отсутствует') is None
