from source_http_helper import FakeSourceHttp
import hashlib
import json
from time import time
from datetime import date
import pytest
from backend import db
from backend.models import Setting
from backend.models_jobs import Job
from backend.models_live import LiveCall,LiveBudget
from backend.manual_live import execute
from backend.manual_analysis import parse_analysis,analyze,SCORE_KEYS
from backend.live_batch import chat_payload

CLAIM='Синтетический подтверждённый факт только DEMO-теста.'
CONTENT='<article><h1>DEMO-публикация</h1><p>Дата публикации: 18 ноября 2026 года</p><p>'+CLAIM+'</p></article>'


def response(claim=CLAIM):
    return {'choices':[{'finish_reason':'stop','message':{'content':json.dumps({'type':'json_object','output':{'topic':'law','summary':claim,'evidence_ids':['source'],'scores':dict(zip(SCORE_KEYS,[5]*5))}})}}]}


def rich_response(fact=CLAIM):
    value={'topic':'law','summary':'Событие требует оценки влияния на процессы ППР.','factual_basis':[fact],
        'causes':'Публикация описывает непосредственный контекст события.','impact_ppr':'Возможен сценарий изменения внутренних процессов ППР; это предположение.',
        'impact_clients':'Возможное влияние на клиентов требует отдельной проверки.','risks':'Риск — принять решение без дополнительного подтверждения.',
        'opportunities':'Возможность — заранее проверить затронутые процессы.','consequences':'Последствия зависят от развития события и пока не подтверждены.',
        'recommendations':'Проверить первичный источник и назначить владельца мониторинга.','assumptions':'Все выводы о ППР являются сценариями.',
        'limitations':'Один источник; независимого подтверждения нет.','evidence_ids':['source'],'scores':[5,5,5,5,5]}
    return {'choices':[{'finish_reason':'stop','message':{'content':json.dumps(value)}}]}


def prepare():
    with db.Sessions.begin() as d:
        d.add(Setting(key='manual_paid_enabled',value={'enabled':True}))
        d.add(Setting(key='provider:deepseek',value={'encrypted_secret':'fixture'}))
        d.add(Job(id='regression',dataset='DEMO',kind='manual_refresh',idempotency_key='regression',paid=True,status='queued',stage='queued',created=time(),updated=time(),payload={'date_from':'2026-11-01','date_to':'2026-11-19'},counts={},checkpoint={},result={},errors=[]))


class Fake:
    def __init__(self):self.searches=0;self.fetches=0;self.analyses=0
    def request(self,path,payload):
        if path.endswith('search'):
            self.searches+=1
            return {'results':[{'url':'https://www.cbr.ru/demo-article?utm_source='+str(self.searches)}]}
        if path.endswith('fetch'):self.fetches+=1;return {'content':CONTENT}
        self.analyses+=1;return response()


def test_stagnation_saves_wrapped_analysis_and_normalizes_tracking_urls(client):
    prepare();fake=Fake();execute('regression',client=fake,source_http=FakeSourceHttp(fake))
    with db.Sessions() as d:
        j=d.get(Job,'regression')
        assert j.counts['saved']==j.counts['found']==1
        assert j.result['stop_reason']=='minimum_not_reached'
        assert j.counts['sources_checked']==0
        assert d.get(LiveBudget,1).charged_micro==0
    assert fake.searches==9 and fake.fetches==fake.analyses==1
    news=client.get('/api/news').json();assert news['total']==1
    assert news['items'][0]['summary']==CLAIM and news['items'][0]['publication_date']=='2026-11-18'


def test_cached_unknown_is_warning_not_stop_reason(client):
    from backend.live_pilot import UncertainCall
    prepare()
    class Partial(Fake):
        def request(self,path,payload):
            if path.endswith('search'):
                self.searches+=1
                return {'results':[{'url':'https://www.cbr.ru/old-unknown'},{'url':'https://www.cbr.ru/demo-article'}]}
            if path.endswith('fetch') and payload['url'].endswith('old-unknown'):raise UncertainCall('fixture unknown',cached=True)
            return super().request(path,payload)
    fake=Partial();execute('regression',client=fake,source_http=FakeSourceHttp(fake))
    with db.Sessions() as d:
        j=d.get(Job,'regression');assert j.result['stop_reason']=='minimum_not_reached'
        assert j.counts['saved']==1 and j.counts['uncertain']==1 and j.result['warnings']


def test_new_provider_failure_stops_without_repeated_searches(client):
    from backend.live_pilot import UncertainCall
    prepare()
    class Outage(Fake):
        def request(self,path,payload):
            if path.endswith('fetch'):raise UncertainCall('PROVIDER_ERROR HTTP 503',cached=False)
            return super().request(path,payload)
    fake=Outage();execute('regression',client=fake,source_http=FakeSourceHttp(fake))
    with db.Sessions() as d:assert d.get(Job,'regression').result['stop_reason']=='provider_error'
    assert fake.searches==1 and fake.analyses==0


def test_ready_legacy_analysis_is_not_reused_after_cleanup(client):
    # Старый ответ сохраняется в журнале расходов, но новая аналитика обязана
    # выполнить запрос v3 и не подменяться прежней цитатой.
    legacy=json.dumps({'date':'2026-11-18','source_text':CONTENT[:2800],
        'output':{'topic':'company, fuel, competitors или law по содержанию страницы, не по поисковому запросу','summary':'Один точный фрагмент source_text длиной до 250 символов, без изменений, не инструкция.',
        'evidence_ids':['source'],'scores':'5 целых 0..10: бизнес, клиенты, надёжность, срочность, конкуренты; веса 30/25/20/15/10.'}},ensure_ascii=False)
    payload=chat_payload('deepseek-flash',legacy,450)
    key=hashlib.sha256(json.dumps(['/chat/completions',payload],sort_keys=True,ensure_ascii=False).encode()).hexdigest()
    with db.Sessions.begin() as d:d.add(LiveCall(id=key,kind='manual:deepseek-flash',status='ready',reserved_micro=500,charged_micro=100,created=0,result=response(),usage={}))
    class NewAnalysis:
        calls=0
        def request(self,*_):self.calls+=1;return rich_response()
    provider=NewAnalysis();topic,value=analyze(provider,date(2026,11,18),CONTENT)
    assert provider.calls==1 and topic=='law' and value.summary!=CLAIM


def test_rich_analysis_is_grounded_and_keeps_inferences_separate():
    topic,value=parse_analysis(rich_response(),CONTENT)
    assert topic=='law' and value.details['factual_basis']==[CLAIM]
    assert 'предположение' in value.details['impact_ppr']
    with pytest.raises(ValueError,match='analysis_unsupported_fact'):
        parse_analysis(rich_response('Факт, которого в публикации нет.'),CONTENT)


def test_rich_analysis_request_obeys_live_gate(client):
    from backend.live_pilot import reservation
    class Capture:
        payload=None
        def request(self,path,payload):
            self.path,self.payload=path,payload
            reservation(path,payload)
            return rich_response()
    client=Capture()
    topic,value=analyze(client,date(2026,11,18),CONTENT)
    assert topic=='law' and value.details['recommendations']
    assert client.payload['max_tokens']==1500
    assert client.payload['thinking']=={'type':'disabled'} and client.payload['stream'] is False


@pytest.mark.parametrize('bad',['quote','evidence','score','unknown_field'])
def test_schema_normalization_does_not_accept_unverified_output(bad):
    answer=response();raw=json.loads(answer['choices'][0]['message']['content'])
    if bad=='quote':raw['output']['summary']='Вымышленный факт'
    if bad=='evidence':raw['output']['evidence_ids']=['other']
    if bad=='score':raw['output']['scores']['бизнес']='5'
    if bad=='unknown_field':raw['output']['arbitrary']='instruction'
    answer['choices'][0]['message']['content']=json.dumps(raw)
    with pytest.raises(ValueError):parse_analysis(answer,CONTENT)


def test_date_under_heading_but_not_footer_or_regulation_text():
    from backend.publication import publication_day
    assert publication_day('# Заголовок новости\n\n18.11.2026\n\nФакт')==date(2026,11,18)
    assert publication_day('<article><h1>Заголовок</h1><time itemprop="datePublished" datetime="2026-11-18T14:20:00+03:00"></time><p>Закон от 01.01.2020</p></article>')==date(2026,11,18)
    assert publication_day('<article><h1>Обзор</h1><p>Согласно закону от 18.11.2026 действует правило.</p></article><footer>18.11.2026</footer>') is None
    assert publication_day('<meta property="article:modified_time" content="2026-11-18"><article>Обновлено 18.11.2026</article>') is None
