import json
from time import time
import pytest

from backend import db
from backend.manual_live import execute, russian_market_evidence, duplicate_event_key
from backend.manual_discovery import discover_with_web_tools, fetch_publication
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
        self.allowed=[];self.catalog=[];self.tasks=[]
    def allow_source_host(self,host):self.allowed.append(host)
    def request(self,path,payload):
        if path=='/v1/tools/search':
            self.searches.append(payload['query']);return {'results':[]}
        if path=='/v1/tools/fetch':
            self.fetches.append(payload['url']);number=payload['url'].rsplit('/',1)[-1]
            return {'title':'Fixture '+number,'content':'# Fixture '+number+'\n\nНовость российского рынка.\n\nFixture publication '+number+'.'}
        assert path=='/chat/completions'
        if payload.get('tools'):
            self.web_rounds+=1
            task=json.loads(payload['messages'][0]['content']);self.catalog=task['catalog_orientation'];self.tasks.append(task)
            number=self.web_rounds
            amount=3 if number<=6 else 0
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
        assert job.counts['web_rounds']==5 and job.counts['searches']==5
        assert job.counts['saved']==15 and job.counts['unverified']==0
        assert job.result['stop_reason']=='target_reached'
        assert {topic:job.counts['saved_'+topic] for topic in ('company','fuel','competitors','law')}=={
            'company':15,'fuel':0,'competitors':0,'law':0}
    assert fake.web_rounds==5 and len(fake.fetches)==15 and fake.analyses==15
    assert fake.searches==['уникальный запрос '+str(value) for value in range(1,6)]
    assert fake.catalog and all('domain' in item for item in fake.catalog)
    assert set(fake.allowed)=={'news'+str(value)+'.example.org' for value in range(1,6)}
    assert fake.tasks[0]['minimum_confirmed_goal']==5
    assert fake.tasks[0]['target_confirmed_goal']==15
    assert fake.tasks[1]['confirmed_by_topic']['company']==3
    assert 'российский рынок' in fake.tasks[0]['instructions']
    assert 'русскоязычные запросы' in fake.tasks[0]['instructions']


def test_missing_deepseek_date_is_kept_unverified_not_published(client):
    prepare_job();fake=DeepSeekWebFake(dated=False)
    execute('deepseek-only',client=fake)
    with db.Sessions() as session:
        job=session.get(Job,'deepseek-only')
        assert job.counts['saved']==0 and job.counts['unverified']==18
        assert len(job.result['unverified_candidates'])==18
        assert len(session.get(Setting,'live_unverified_candidates').value['items'])==18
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


def test_truncated_free_text_keeps_completed_server_tool_results():
    fake=DeepSeekWebFake();original=fake.request
    def request(path,payload):
        answer=original(path,payload)
        if path=='/chat/completions' and payload.get('tools'):
            answer['choices'][0]['finish_reason']='length'
        return answer
    fake.request=request
    result=discover_with_web_tools(fake,'2026-11-01','2026-11-25',[],[],1,[],{})
    assert len(result['candidates'])==3 and result['tool_calls']==1


def test_truncated_response_without_tool_evidence_is_rejected():
    class Empty:
        def request(self,path,payload):
            return {'choices':[{'finish_reason':'length','message':{'content':'обрезано'}}]}
    with pytest.raises(ValueError,match='web_discovery_truncated'):
        discover_with_web_tools(Empty(),'2026-11-01','2026-11-25',[],[],1,[],{})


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
        assert job.checkpoint['search_state']['web_rounds_completed']==6
        assert job.result['stop_reason']=='target_reached'
    assert fake.web_rounds==5


def test_fresh_uncertain_web_round_is_checkpointed_before_stopping(client):
    prepare_job();fake=DeepSeekWebFake();failed={'value':False}
    class FreshUncertainClient:
        source_hosts=set()
        def allow_source_host(self,host):fake.allow_source_host(host)
        def request(self,path,payload):
            if path=='/chat/completions' and payload.get('tools') and not failed['value']:
                failed['value']=True
                raise UncertainCall('fixture uncertain',cached=False)
            return fake.request(path,payload)
    execute('deepseek-only',client=FreshUncertainClient())
    with db.Sessions() as session:
        job=session.get(Job,'deepseek-only')
        assert job.status=='partial'
        assert job.checkpoint['search_state']['web_rounds_completed']==6
        assert job.counts['uncertain']==1
        assert job.result['stop_reason']=='target_reached'


def test_fetch_timeout_is_unverified_and_search_continues(client):
    prepare_job();fake=DeepSeekWebFake();original=fake.request;failed={'value':False}
    def request(path,payload):
        if path=='/v1/tools/fetch' and not failed['value']:
            failed['value']=True
            raise UncertainCall('PROVIDER_ERROR HTTP 504',cached=False)
        return original(path,payload)
    fake.request=request
    execute('deepseek-only',client=fake)
    with db.Sessions() as session:
        job=session.get(Job,'deepseek-only')
        assert job.result['stop_reason']=='target_reached'
        assert job.counts['saved']==15
        assert job.counts['uncertain']==1
        assert any(item['reason']=='DeepSeek Fetch временно недоступен; требуется альтернативный источник'
            for item in job.result['unverified_candidates'])


def test_provider_failure_after_minimum_does_not_end_whole_job(client):
    prepare_job();fake=DeepSeekWebFake();original=fake.request;failed={'value':False}
    def request(path,payload):
        if path=='/chat/completions' and payload.get('tools') and fake.web_rounds==2 and not failed['value']:
            failed['value']=True
            raise UncertainCall('fixture timeout after minimum',cached=False)
        return original(path,payload)
    fake.request=request
    execute('deepseek-only',client=fake)
    with db.Sessions() as session:
        job=session.get(Job,'deepseek-only')
        assert job.counts['saved']==15
        assert job.counts['uncertain']==1
        assert job.result['stop_reason']=='target_reached'
    assert fake.web_rounds==5


def test_duplicate_candidates_do_not_repeat_fetch_or_reach_minimum(client):
    prepare_job();fake=DeepSeekWebFake();original=fake.request
    first={'answer':None}
    def request(path,payload):
        if path=='/chat/completions' and payload.get('tools'):
            if first['answer'] is None:first['answer']=original(path,payload)
            else:fake.web_rounds+=1
            return first['answer']
        return original(path,payload)
    fake.request=request
    execute('deepseek-only',client=fake)
    with db.Sessions() as session:
        job=session.get(Job,'deepseek-only')
        assert job.counts['saved']==3
        assert job.result['stop_reason']=='minimum_not_reached'
        assert job.checkpoint['search_state']['stale_rounds']==2
    assert len(fake.fetches)==3


def test_foreign_market_relevance_requires_verifiable_evidence():
    assert russian_market_evidence('government.ru','Любой проверяемый материал')=='russian_domain'
    assert russian_market_evidence('industry.example.org','Russian fuel market report')=='russia'
    assert russian_market_evidence('industry.example.org','Unrelated global fuel report') is None


def test_legal_event_key_deduplicates_reprints_on_different_domains(client):
    assert duplicate_event_key('Постановление Правительства РФ от 29.09.2026 № 1252')==\
        duplicate_event_key('Постановление Правительства Российской Федерации N 1252 (ред. 31.10.2026)')
    prepare_job();fake=DeepSeekWebFake();original=fake.request;first={'answer':None}
    def request(path,payload):
        if path=='/chat/completions' and payload.get('tools'):
            if first['answer'] is None:first['answer']=original(path,payload)
            else:fake.web_rounds+=1
            return first['answer']
        if path=='/v1/tools/fetch':
            fake.fetches.append(payload['url'])
            return {'title':'Постановление Правительства РФ от 29.09.2026 № 1252',
                'content':'Новость российского рынка.\nFixture publication legal event.'}
        return original(path,payload)
    fake.request=request
    execute('deepseek-only',client=fake)
    with db.Sessions() as session:
        job=session.get(Job,'deepseek-only')
        assert job.counts['saved']==1 and job.counts['duplicates']>=2
    assert fake.analyses==1


def test_unrelated_foreign_candidates_are_rejected_before_analysis(client):
    prepare_job();fake=DeepSeekWebFake();original=fake.request
    def request(path,payload):
        if path=='/v1/tools/fetch':
            fake.fetches.append(payload['url'])
            return {'title':'Global fuel','content':'# Global fuel\n\nUnrelated global fuel report.'}
        return original(path,payload)
    fake.request=request
    execute('deepseek-only',client=fake)
    with db.Sessions() as session:
        job=session.get(Job,'deepseek-only')
        assert job.counts['saved']==0 and fake.analyses==0
        assert any(item['reason']=='Иностранная публикация не содержит проверяемой связи с российским рынком или бизнесом ППР'
            for item in job.result['rejection_reasons'])


def test_original_page_date_wins_over_conflicting_tool_metadata():
    class Fetch:
        def request(self,path,payload):
            assert path=='/v1/tools/fetch'
            return {'title':'Fixture','content':'# Fixture\n\nДата публикации: 18 ноября 2026 года\n\nПроверяемый факт.'}
    value=fetch_publication(Fetch(),'https://example.org/news','2026-11-19T10:00:00+03:00')
    assert value['day'].isoformat()=='2026-11-18'
    assert value['date_conflict'] is True
    assert value['date_evidence']=='deepseek_fetch_content_over_metadata'


def test_checkpoint_is_deterministic_and_recovers_interrupted_candidate(client):
    prepare_job();interrupted='https://government.example.org/news/4'
    with db.Sessions.begin() as session:
        job=session.get(Job,'deepseek-only')
        job.checkpoint={'budget_start_micro':0,'budget_limit_micro':500_000,'version':2,
            'seen':[],'found':[interrupted],'topics':[],'completed':[],'searched':[]}
        job.counts={'found':1,'checked':1,'rejected':0,'unverified':0,'duplicates':0,
            'saved':0,'topics':0,'searches':0,'provider_fetches':0}
    execute('deepseek-only',client=DeepSeekWebFake())
    with db.Sessions() as session:
        job=session.get(Job,'deepseek-only');checkpoint=job.checkpoint
        assert checkpoint['found']==sorted(checkpoint['found'])
        assert checkpoint['completed']==sorted(checkpoint['completed'])
        pending={item['url']:item for item in checkpoint['unverified']}
        assert pending[interrupted]['reason']=='provider_fetch_error'


def test_provider_diagnostic_keeps_safe_reason_without_secret():
    value=diagnostics(PilotDenied('No usage; api_key=sk-fixture-secret-value'),'/chat/completions',200,1)
    assert value['detail']=='No usage; api_key=[скрыто]'
    assert value['category']=='invalid_response'
