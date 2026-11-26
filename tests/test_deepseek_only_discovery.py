import json
from time import time
import pytest

from backend import db
from backend.manual_live import execute
from backend.models import Setting
from backend.models_jobs import Job
from backend.live_pilot import PilotDenied, UncertainCall, WEB_TOOL_RESERVE_MICRO, diagnostics, reservation


def prepare_job(identifier='deepseek-only'):
    with db.Sessions.begin() as session:
        session.add(Setting(key='manual_paid_enabled',value={'enabled':True}))
        session.add(Setting(key='provider:deepseek',value={'encrypted_secret':'fixture'}))
        session.add(Job(id=identifier,dataset='DEMO',kind='manual_refresh',idempotency_key=identifier,
            paid=True,status='queued',stage='queued',created=time(),updated=time(),
            payload={'date_from':'2026-11-01','date_to':'2026-11-25'},counts={},checkpoint={},result={},errors=[]))


class DeepSeekWebFake:
    def __init__(self,dated=True):
        self.dated=dated;self.web_rounds=0;self.searches=[];self.fetches=[];self.analyses=0
        self.allowed=[];self.catalog=[]
    def allow_source_host(self,host):self.allowed.append(host)
    def request(self,path,payload):
        if path=='/v1/tools/search':
            self.searches.append(payload['query']);return {'results':[]}
        if path=='/v1/tools/fetch':
            self.fetches.append(payload['url']);number=payload['url'].rsplit('/',1)[-1]
            return {'title':'Fixture '+number,'content':'# Fixture '+number+'\n\nFixture publication '+number+'.'}
        assert path=='/chat/completions'
        if payload.get('tools'):
            self.web_rounds+=1
            task=json.loads(payload['messages'][0]['content']);self.catalog=task['catalog_orientation']
            number=self.web_rounds
            amount=2 if number<3 else 1
            sources=[{'type':'url','url':f'https://news{number}.example.org/item/{number}-{index}',
                'title':f'Fixture {number}-{index}','snippet':'Проверяемый материал',
                'published_at':'2026-11-18T10:00:00+03:00' if self.dated else None} for index in range(amount)]
            call={'index':0,'id':'call-'+str(number),'type':'deepseek_web_search','kind':'search',
                'action':{'type':'search','queries':['уникальный запрос '+str(number)]},
                'status':'completed','sources':sources}
            return {'choices':[{'finish_reason':'stop','message':{'content':'','server_tool_calls':[{'index':0,'calls':[call]}]}}]}
        self.analyses+=1
        task=json.loads(payload['messages'][-1]['content'])
        quote=next(line for line in task['source_text'].splitlines() if line.startswith('Fixture publication'))
        return {'choices':[{'finish_reason':'stop','message':{'content':json.dumps({
            'topic':'company','summary':quote,'evidence_ids':['source'],'scores':[5,5,5,5,5]})}}]}


def test_live_discovery_uses_only_deepseek_web_search_and_fetch(client,monkeypatch):
    prepare_job();fake=DeepSeekWebFake()
    monkeypatch.setattr('backend.source_reader.discover',lambda *_:(_ for _ in ()).throw(AssertionError('RSS/HTML discovery is disabled')))
    monkeypatch.setattr('backend.source_reader.read_publication',lambda *_:(_ for _ in ()).throw(AssertionError('Local page parser is disabled')))
    execute('deepseek-only',client=fake)
    with db.Sessions() as session:
        job=session.get(Job,'deepseek-only')
        assert job.result['discovery_mode']=='deepseek_web_only'
        assert job.counts['web_rounds']==3 and job.counts['searches']==3
        assert job.counts['saved']==5 and job.counts['unverified']==0
        assert job.result['stop_reason']=='search_exhausted'
    assert fake.web_rounds==3 and len(fake.fetches)==5 and fake.analyses==5
    assert fake.searches==['уникальный запрос 1','уникальный запрос 2','уникальный запрос 3']
    assert fake.catalog and all('domain' in item for item in fake.catalog)
    assert set(fake.allowed)=={'news1.example.org','news2.example.org','news3.example.org'}


def test_missing_deepseek_date_is_kept_unverified_not_published(client):
    prepare_job();fake=DeepSeekWebFake(dated=False)
    execute('deepseek-only',client=fake)
    with db.Sessions() as session:
        job=session.get(Job,'deepseek-only')
        assert job.counts['saved']==0 and job.counts['unverified']==5
        assert len(job.result['unverified_candidates'])==5
        assert len(session.get(Setting,'live_unverified_candidates').value['items'])==5
    assert fake.analyses==0


def test_web_tool_payload_is_budgeted_and_strictly_limited():
    payload={'model':'deepseek-flash','messages':[{'role':'user','content':'Найди публикации за период.'}],
        'max_tokens':1200,'thinking':{'type':'disabled'},
        'tools':[{'type':'deepseek_web_search'},{'type':'deepseek_read_url'}],
        'tool_choice':'auto','safety_check':{'level':'high'},'stream':False}
    assert reservation('/chat/completions',payload)==WEB_TOOL_RESERVE_MICRO
    assert WEB_TOOL_RESERVE_MICRO < 500_000
    with pytest.raises(PilotDenied):
        reservation('/chat/completions',{**payload,'tools':[{'type':'web_search'}]})


def test_cached_uncertain_web_round_is_skipped_without_repeat(client):
    prepare_job();fake=DeepSeekWebFake();original=fake.request;failed={'value':False}
    def request(path,payload):
        if path=='/chat/completions' and payload.get('tools') and not failed['value']:
            failed['value']=True
            raise UncertainCall('fixture uncertain',cached=True)
        return original(path,payload)
    fake.request=request
    execute('deepseek-only',client=fake)
    with db.Sessions() as session:
        job=session.get(Job,'deepseek-only')
        assert job.counts['uncertain']==1
        assert job.checkpoint['search_state']['web_rounds_completed']==3
        assert job.result['stop_reason']=='minimum_not_reached'
    assert fake.web_rounds==2


def test_fresh_uncertain_web_round_is_checkpointed_before_stopping(client):
    prepare_job();fake=DeepSeekWebFake()
    class FreshUncertainClient:
        source_hosts=set()
        def allow_source_host(self,host):fake.allow_source_host(host)
        def request(self,path,payload):
            if path=='/chat/completions' and payload.get('tools'):
                raise UncertainCall('fixture uncertain',cached=False)
            return fake.request(path,payload)
    execute('deepseek-only',client=FreshUncertainClient())
    with db.Sessions() as session:
        job=session.get(Job,'deepseek-only')
        assert job.status=='partial'
        assert job.checkpoint['search_state']['web_rounds_completed']==1
        assert job.counts['uncertain']==1
        assert job.result['stop_reason']=='provider_error'


def test_provider_diagnostic_keeps_safe_reason_without_secret():
    value=diagnostics(PilotDenied('No usage; api_key=sk-fixture-secret-value'),'/chat/completions',200,1)
    assert value['detail']=='No usage; api_key=[скрыто]'
    assert value['category']=='invalid_response'
