import json
import re
from time import time
from types import SimpleNamespace
import httpx
import pytest
from backend import db
from backend.models import Source,Setting
from backend.models_jobs import Job
from backend.models_live import LiveBudget
from backend.manual_live import execute
from backend.source_reader import SourceHttp,SourceTransport,SourceError,discover,parse_feed
from backend.publication import publication_day
from backend.source_reader import read_publication

BASE='https://source.example.org'


def source(identifier='active',kind='rss',path='/feed',status='verified'):
    return Source(id=identifier,dataset='LIVE',name='DEMO test source',section_url=BASE+path,topic='company',kind=kind,status=status,enabled=True,trust=2)


def prepare(sources):
    with db.Sessions.begin() as d:
        d.add_all(sources)
        d.add(Setting(key='manual_paid_enabled',value={'enabled':True}))
        d.add(Setting(key='provider:deepseek',value={'encrypted_secret':'fixture-not-a-real-key'}))
        d.add(Job(id='source-first',dataset='DEMO',kind='manual_refresh',idempotency_key='source-first',paid=True,status='queued',stage='queued',created=time(),updated=time(),payload={'date_from':'2026-11-01','date_to':'2026-11-19'},counts={},checkpoint={},result={},errors=[]))


def page(index,day='2026-11-18'):
    return f'<meta property="article:published_time" content="{day}"><article><h1>Fixture {index}</h1><p>Fixture publication {index}.</p></article>'


class Analysis:
    supports_discovery_planner=True
    def __init__(self,search_allowed=False):self.searches=0;self.analyses=0;self.plans=0;self.fetches=0;self.search_allowed=search_allowed
    def request(self,path,payload):
        if path=='/v1/tools/fetch':
            self.fetches+=1;return {'content':'Undated source material without publication date.'}
        if path.endswith('search'):
            assert self.search_allowed,'Sources already supplied 30 publications: search forbidden'
            self.searches+=1;return {'results':[]}
        assert path=='/chat/completions'
        task=json.loads(payload['messages'][-1]['content'])
        if task.get('schema_version')=='manual-discovery-v1':
            self.plans+=1
            return {'choices':[{'finish_reason':'stop','message':{'content':json.dumps({'queries':[{'topic':'company','query':'новости ППР ноябрь 2026'}]})}}]}
        self.analyses+=1
        quote=re.search(r'Fixture publication [0-9]+[.]',task['source_text'])[0]
        return {'choices':[{'finish_reason':'stop','message':{'content':json.dumps({'topic':'company','summary':quote,'evidence_ids':['source'],'scores':[5]*5})}}]}


def test_thirty_rss_publications_saved_before_any_paid_search(client):
    prepare([source()]);requests=[]
    def handler(request):
        requests.append(str(request.url))
        if request.url.path=='/robots.txt':return httpx.Response(404)
        if request.url.path=='/feed':return httpx.Response(200,headers={'Content-Type':'application/rss+xml'},text='<rss><channel>'+''.join(f'<item><link>{BASE}/news/{i}</link></item>' for i in range(31))+'</channel></rss>')
        return httpx.Response(200,headers={'Content-Type':'text/html'},text=page(int(request.url.path.rsplit('/',1)[1])))
    provider=Analysis();http=SourceHttp({'source.example.org'},transport=httpx.MockTransport(handler))
    try:execute('source-first',client=provider,source_http=http)
    finally:http.close()
    with db.Sessions() as d:
        j=d.get(Job,'source-first');assert j.counts['sources_checked']==1 and j.counts['saved']==30
        assert j.result['stop_reason']=='target_reached' and d.get(LiveBudget,1).charged_micro==0
    assert provider.analyses==30 and provider.searches==0
    assert len([r for r in requests if '/news/' in r])==30
    assert client.get('/api/news?page_size=100').json()['total']==30


@pytest.mark.parametrize('kind,body,ctype,links',[
 ('rss','<feed xmlns="http://www.w3.org/2005/Atom"><entry><link href="/news/1"/></entry></feed>','application/atom+xml',[BASE+'/news/1']),
 ('api','{"items":[{"url":"/news/1"}]}','application/json',[BASE+'/news/1']),
 ('html','<main><a href="?id=1">Article</a></main>','text/html',[BASE+'/feed?id=1']),
 ('html','<link rel="alternate" type="application/rss+xml" href="/rss">','text/html',[BASE+'/news/1']),
])
def test_api_atom_html_and_discovered_rss_are_read_directly(kind,body,ctype,links):
    def handler(request):
        if request.url.path=='/robots.txt':return httpx.Response(404)
        if request.url.path=='/rss':return httpx.Response(200,headers={'Content-Type':'application/rss+xml'},text='<rss><channel><item><link>/news/1</link></item></channel></rss>')
        return httpx.Response(200,headers={'Content-Type':ctype},text=body)
    http=SourceHttp({'source.example.org'},transport=httpx.MockTransport(handler))
    try:assert discover(http,source(kind=kind))==links
    finally:http.close()


def test_rejection_counts_and_inactive_sources(client):
    prepare([source(),source('pending',path='/must-not-read',status='pending')])
    requests=[]
    def handler(request):
        requests.append(request.url.path)
        assert request.url.path!='/must-not-read'
        if request.url.path=='/robots.txt':return httpx.Response(404)
        if request.url.path=='/feed':return httpx.Response(200,headers={'Content-Type':'application/rss+xml'},text='<rss><channel>'+''.join(f'<item><link>{BASE}/news/{i}</link></item>' for i in range(3))+'</channel></rss>')
        if request.url.path=='/news/2':return httpx.Response(403)
        return httpx.Response(200,headers={'Content-Type':'text/html'},text=page(0) if request.url.path=='/news/0' else '<article><h1>No date</h1><p>Undated source material with enough text.</p></article>')
    provider=Analysis(search_allowed=True);http=SourceHttp({'source.example.org'},transport=httpx.MockTransport(handler))
    try:execute('source-first',client=provider,source_http=http)
    finally:http.close()
    with db.Sessions() as d:
        j=d.get(Job,'source-first');assert j.counts['sources_checked']==1 and j.counts['saved']==1 and j.counts['rejected']==0
        assert j.counts['unverified']==2 and j.result['stop_reason']=='minimum_not_reached'
        assert len(j.result['unverified_candidates'])==2
        assert j.counts['searches']==provider.searches==9
        assert provider.analyses==1
        assert provider.fetches==1 and len(j.checkpoint['unverified'])==2
        assert len(d.get(Setting,'live_unverified_candidates').value['items'])==2


def test_rss_publication_date_is_valid_evidence_when_page_has_no_date(client):
    prepare([source()])
    def handler(request):
        if request.url.path=='/robots.txt':return httpx.Response(404)
        if request.url.path=='/feed':
            return httpx.Response(200,headers={'Content-Type':'application/rss+xml'},text='<rss><channel><item><link>'+BASE+'/news/7</link><pubDate>Wed, 18 Nov 2026 10:00:00 +0300</pubDate></item></channel></rss>')
        return httpx.Response(200,headers={'Content-Type':'text/html'},text='<article><h1>Fixture 7</h1><p>Fixture publication 7.</p></article>')
    provider=Analysis(search_allowed=True);http=SourceHttp({'source.example.org'},transport=httpx.MockTransport(handler))
    try:execute('source-first',client=provider,source_http=http)
    finally:http.close()
    with db.Sessions() as d:
        job=d.get(Job,'source-first');assert job.counts['saved']==1 and job.counts['unverified']==0
    assert provider.fetches==0


def test_parser_failure_uses_verified_fetch_without_publishing_unverified(client):
    prepare([source()])
    class FetchAnalysis(Analysis):
        def request(self,path,payload):
            if path=='/v1/tools/fetch':
                self.fetches+=1
                return {'title':'Fixture 8','content':'# Fixture 8\n\n18.11.2026\n\nFixture publication 8.'}
            return super().request(path,payload)
    def handler(request):
        if request.url.path=='/robots.txt':return httpx.Response(404)
        if request.url.path=='/feed':return httpx.Response(200,headers={'Content-Type':'application/rss+xml'},text='<rss><channel><item><link>'+BASE+'/news/8</link></item></channel></rss>')
        return httpx.Response(200,headers={'Content-Type':'text/html'},text='<html><body>broken layout without article</body></html>')
    provider=FetchAnalysis(search_allowed=True);http=SourceHttp({'source.example.org'},transport=httpx.MockTransport(handler))
    try:execute('source-first',client=provider,source_http=http)
    finally:http.close()
    with db.Sessions() as d:
        job=d.get(Job,'source-first');assert job.counts['saved']==1 and job.counts['unverified']==0
    assert provider.fetches==1 and provider.analyses==1


def test_search_continues_on_alternative_source_until_five_confirmed(client):
    prepare([source()])
    class AutonomousAnalysis(Analysis):
        def request(self,path,payload):
            if path.endswith('search'):
                self.searches+=1
                return {'results':[{'url':f'https://alternative.example.org/news/{i}','title':f'Fixture {i}'} for i in range(5)]} if self.searches==1 else {'results':[]}
            return super().request(path,payload)
    def handler(request):
        if request.url.path=='/robots.txt':return httpx.Response(404)
        if request.url.path=='/feed':return httpx.Response(503)
        index=int(request.url.path.rsplit('/',1)[1])
        return httpx.Response(200,headers={'Content-Type':'text/html'},text=page(index))
    provider=AutonomousAnalysis(search_allowed=True);http=SourceHttp({'source.example.org'},transport=httpx.MockTransport(handler))
    try:execute('source-first',client=provider,source_http=http)
    finally:http.close()
    with db.Sessions() as d:
        job=d.get(Job,'source-first')
        assert job.counts['saved']==5 and job.counts['sources_failed']==1
        assert job.result['stop_reason']=='search_exhausted'
        assert job.counts['unverified']==1 and job.result['unverified_candidates'][0]['source_id']=='active'
    assert provider.plans==1 and provider.searches==9 and provider.analyses==5


def test_robots_redirect_dns_and_xml_entities_are_not_bypassed(monkeypatch):
    requested=[]
    def handler(request):
        requested.append(str(request.url))
        if request.url.path=='/robots.txt':return httpx.Response(200,text='User-agent: *\nDisallow: /blocked')
        return httpx.Response(302,headers={'Location':'https://127.0.0.1/private'})
    http=SourceHttp({'source.example.org'},transport=httpx.MockTransport(handler))
    try:
        with pytest.raises(SourceError,match='robots_denied'):http.get(BASE+'/blocked')
        with pytest.raises(SourceError,match='unsafe_url'):http.get(BASE+'/redirect')
        assert not any('127.0.0.1' in v for v in requested)
    finally:http.close()
    monkeypatch.setattr('socket.getaddrinfo',lambda *a,**k:[(None,None,None,None,('127.0.0.1',443))])
    transport=SourceTransport()
    try:
        with pytest.raises(SourceError,match='unsafe_dns'):transport.handle_request(httpx.Request('GET',BASE))
    finally:transport.close()
    with pytest.raises(SourceError,match='xml_entities'):parse_feed('<!DOCTYPE rss [<!ENTITY x SYSTEM "file:///etc/passwd">]><rss/>',BASE)


def test_source_transport_prefers_public_ipv4_before_ipv6(monkeypatch):
    monkeypatch.setattr('socket.getaddrinfo',lambda *a,**k:[
        (None,None,None,None,('2606:4700:4700::1111',443)),
        (None,None,None,None,('1.1.1.1',443)),
    ])
    requested=[]
    transport=SourceTransport()
    transport.inner=httpx.MockTransport(lambda request:(requested.append(request.url.host) or httpx.Response(200,content=b'ok')))
    try:
        response=transport.handle_request(httpx.Request('GET',BASE+'/news'))
        assert response.status_code==200 and requested==['1.1.1.1']
    finally:transport.close()


def test_source_crawl_policy_is_respected_without_waiting_minutes():
    def handler(request):
        assert request.url.path=='/robots.txt'
        return httpx.Response(200,text='User-agent: *\nCrawl-delay: 120\n')
    http=SourceHttp({'source.example.org'},transport=httpx.MockTransport(handler))
    try:
        with pytest.raises(SourceError,match='crawl_policy'):http.get(BASE+'/feed')
    finally:http.close()


@pytest.mark.parametrize(('url','html','expected'),[
    ('https://www.cbr.ru/press/event/?id=1',
     '<meta property="article:modified_time" content="2026-11-24">'
     '<main id="content"><h1>Событие Банка России</h1>'
     '<span class="news-info-line_date">18 ноября 2026 года</span><p>Подтвержденный факт.</p></main>',
     '2026-11-18'),
    ('https://www.petrolplus.ru/about-company/news/item/',
     '<main><h1>Новость ППР</h1><div class="news-intro__date">20-11-2026</div>'
     '<p>Подтвержденный факт.</p></main>',
     '2026-11-20'),
    ('https://fas.gov.ru/news/1',
     '<html><head><title>Новость ФАС</title><script>const captcha=true</script></head>'
     '<body><div class="page_material_block"><h1>Решение ФАС</h1>'
     '<div class="date_block_content">25 ноября 2026, 11:00</div>'
     '<p>Подтвержденный факт антимонопольного органа.</p>'
     '<div class="material_item_date">24 ноября 2026</div></div></body></html>',
     '2026-11-25'),
])
def test_verified_source_layouts_use_publication_date(url,html,expected):
    assert publication_day('',html,source_url=url).isoformat()==expected


def test_public_article_is_not_blocked_by_captcha_word_in_script():
    html=('<html><head><title>Открытая новость ФАС</title><script>const captcha=true</script></head>'
          '<body><div class="page_material_block"><h1>Открытая публикация</h1>'
          '<div class="date_block_content">25 ноября 2026</div><p>Доступный подтвержденный текст публикации.</p>'
          '</div></body></html>')
    def handler(request):
        if request.url.path=='/robots.txt':return httpx.Response(404)
        return httpx.Response(200,headers={'Content-Type':'text/html'},text=html)
    http=SourceHttp({'fas.gov.ru'},transport=httpx.MockTransport(handler))
    try:
        value=read_publication(http,'https://fas.gov.ru/news/1')
        assert value['title']=='Открытая публикация'
    finally:http.close()


def test_real_access_challenge_title_is_still_blocked():
    html='<html><head><title>Captcha — проверка безопасности</title></head><body><main><h1>Wait</h1><p>Challenge page content.</p></main></body></html>'
    def handler(request):
        if request.url.path=='/robots.txt':return httpx.Response(404)
        return httpx.Response(200,headers={'Content-Type':'text/html'},text=html)
    http=SourceHttp({'fas.gov.ru'},transport=httpx.MockTransport(handler))
    try:
        with pytest.raises(SourceError,match='access_restricted'):
            read_publication(http,'https://fas.gov.ru/news/1')
    finally:http.close()
