"""Прямое чтение проверенных активных источников без платного провайдера."""
import ipaddress
import json
import re
import socket
from datetime import datetime
from email.utils import parsedate_to_datetime
from time import monotonic,sleep
from urllib.parse import urlsplit,urljoin
from urllib.robotparser import RobotFileParser
from xml.etree import ElementTree
import httpx
from bs4 import BeautifulSoup
from sqlalchemy import select
from backend.collectors import normalized_url,MAX_BYTES
from backend.models import Source
from backend import db

AGENT='PPRIntelligenceHub'

class SourceError(ValueError):
    def __init__(self,code):super().__init__(code);self.code=code


def active_sources():
    with db.Sessions() as d:
        rows=list(d.scalars(select(Source).where(Source.enabled.is_(True),Source.status=='verified',Source.dataset.in_(['DEMO','LIVE'])).order_by(Source.topic,Source.id)))
        unique={}
        for row in rows:
            try:key=normalized_url(row.section_url)
            except ValueError:key=row.section_url
            unique.setdefault(key,row)
        return list(unique.values())


class SourceTransport(httpx.BaseTransport):
    def __init__(self):self.inner=httpx.HTTPTransport(retries=0)
    def handle_request(self,request):
        host=request.url.host
        if request.url.scheme!='https' or request.url.port not in (None,443) or request.method!='GET':raise SourceError('unsafe_url')
        addresses={r[4][0] for r in socket.getaddrinfo(host,443,type=socket.SOCK_STREAM)}
        if not addresses or any(not ipaddress.ip_address(ip).is_global or ipaddress.ip_address(ip).is_multicast for ip in addresses):raise SourceError('unsafe_dns')
        content=request.read();last_error=None
        # В Codespaces DNS часто возвращает IPv6 первым, хотя у контейнера нет
        # рабочего IPv6-маршрута. Перебираем только уже проверенные публичные IP,
        # сохраняя исходные Host и SNI; это не ослабляет защиту от DNS rebinding.
        ordered=sorted(addresses,key=lambda value:(ipaddress.ip_address(value).version,value))
        for address in ordered:
            pinned=httpx.Request(request.method,request.url.copy_with(host=address),headers={**dict(request.headers),'host':host},content=content,extensions={**request.extensions,'sni_hostname':host})
            try:return self.inner.handle_request(pinned)
            except (httpx.HTTPError,OSError) as error:last_error=error
        if last_error:raise last_error
        raise SourceError('network')
    def close(self):self.inner.close()


class SourceHttp:
    def __init__(self,hosts,transport=None):
        self.hosts=set(hosts)-{'api.deepseek.com'};self.cache={};self.robots={};self.last_request={};self.feed_dates={}
        self.client=httpx.Client(transport=transport or SourceTransport(),trust_env=False,follow_redirects=False,timeout=httpx.Timeout(10,connect=5),headers={'User-Agent':AGENT})
    def close(self):self.client.close()
    def valid(self,url):
        try:url=normalized_url(url)
        except (ValueError,TypeError):raise SourceError('unsafe_url') from None
        p=urlsplit(url)
        if p.scheme!='https' or p.hostname not in self.hosts or p.port not in (None,443):raise SourceError('unapproved_host')
        return url
    def _read(self,url,robots=False):
        for _ in range(4):
            url=self.valid(url)
            if not robots:self._allowed(url)
            if url in self.cache:return self.cache[url]
            if not robots:self._pace(url)
            try:
                with self.client.stream('GET',url) as r:
                    if r.is_redirect:
                        url=self.valid(urljoin(url,r.headers.get('location','')));continue
                    if robots and r.status_code==404:return url,'text/plain',''
                    if r.status_code!=200:raise SourceError('http_'+str(r.status_code))
                    raw=bytearray()
                    for chunk in r.iter_bytes(chunk_size=16384):
                        raw.extend(chunk)
                        if len(raw)>MAX_BYTES:raise SourceError('too_large')
                    header=r.headers.get('content-type','');charset=re.search(r'charset=[\"\']?([a-zA-Z0-9_-]+)',header,re.I)
                    encoding=charset[1].lower() if charset else 'utf-8-sig'
                    if encoding not in ('utf-8','utf-8-sig','windows-1251','cp1251','koi8-r','ascii'):raise SourceError('encoding')
                    try:text=raw.decode(encoding)
                    except UnicodeDecodeError:raise SourceError('encoding') from None
                    value=(url,header.split(';')[0].lower(),text)
                    self.cache[url]=value;return value
            except httpx.TimeoutException:raise SourceError('timeout') from None
            except (httpx.HTTPError,OSError):raise SourceError('network') from None
        raise SourceError('redirect_limit')
    def _allowed(self,url):
        p=urlsplit(url);origin='https://'+p.netloc
        if origin not in self.robots:
            _,_,body=self._read(origin+'/robots.txt',robots=True)
            parser=RobotFileParser();parser.parse(body.splitlines());self.robots[origin]=parser
        if not self.robots[origin].can_fetch(AGENT,url):raise SourceError('robots_denied')
    def _pace(self,url):
        p=urlsplit(url);origin='https://'+p.netloc;parser=self.robots[origin]
        rate=parser.request_rate(AGENT) or parser.request_rate('*')
        delay=max(parser.crawl_delay(AGENT) or parser.crawl_delay('*') or 0,rate.seconds/rate.requests if rate and rate.requests else 0)
        if delay>10:raise SourceError('crawl_policy')
        wait=self.last_request.get(origin,0)+delay-monotonic()
        if wait>0:sleep(wait)
        self.last_request[origin]=monotonic()
    def get(self,url):return self._read(url)


def parse_feed(body,base,date_evidence=None):
    if re.search(r'<!DOCTYPE|<!ENTITY',body,re.I):raise SourceError('xml_entities')
    try:root=ElementTree.fromstring(body)
    except ElementTree.ParseError:raise SourceError('feed_format') from None
    values=[]
    for item in root.findall('./channel/item'):
        link=item.findtext('link')
        if link:
            value=urljoin(base,link.strip());values.append(value)
            published=item.findtext('pubDate')
            if date_evidence is not None and published:
                try:date_evidence[value]=parsedate_to_datetime(published).date().isoformat()
                except (TypeError,ValueError,OverflowError):pass
    for entry in root.findall('{http://www.w3.org/2005/Atom}entry'):
        value=None
        for link in entry.findall('{http://www.w3.org/2005/Atom}link'):
            if link.get('rel','alternate')=='alternate' and link.get('href'):value=urljoin(base,link.get('href'));values.append(value);break
        published=entry.findtext('{http://www.w3.org/2005/Atom}published')
        if date_evidence is not None and value and published:
            try:date_evidence[value]=datetime.fromisoformat(published.replace('Z','+00:00')).date().isoformat()
            except (TypeError,ValueError):pass
    return values[:100]


def discover(http,source):
    address,kind,body=http.get(source.section_url)
    if source.kind=='rss' or kind in ('application/rss+xml','application/atom+xml','application/xml','text/xml'):return parse_feed(body,address,http.feed_dates)
    if source.kind=='api' or kind=='application/json':
        try:value=json.loads(body)
        except ValueError:raise SourceError('api_format') from None
        items=value if isinstance(value,list) else value.get('items',[]) if isinstance(value,dict) else []
        if not isinstance(items,list):raise SourceError('api_format')
        return [urljoin(address,item.get('url') or item.get('link')) for item in items[:100] if isinstance(item,dict) and isinstance(item.get('url') or item.get('link'),str)]
    if kind not in ('text/html','application/xhtml+xml'):raise SourceError('unsupported_format')
    html=BeautifulSoup(body,'html.parser')
    for feed in html.select('link[rel~=alternate][href]'):
        if feed.get('type') in ('application/rss+xml','application/atom+xml'):
            target=urljoin(address,feed['href']);feed_url,_,xml=http.get(target);return parse_feed(xml,feed_url,http.feed_dates)
    root=html.find('main') or html.find('body') or html
    values=[address] if html.find('article') and html.find('h1') else []
    for link in root.select('a[href]'):
        value=urljoin(address,link['href'])
        if link.get_text(' ',strip=True) and value.split('#',1)[0]!=address.split('#',1)[0]:values.append(value)
    return list(dict.fromkeys(values))[:100]


def read_publication(http,url):
    address,kind,body=http.get(url)
    if kind not in ('text/html','application/xhtml+xml'):raise SourceError('article_format')
    html=BeautifulSoup(body,'html.parser')
    from backend.source_layout import layout
    known_root,_=layout(html,address)
    title_text=html.title.get_text(' ',strip=True).lower() if html.title else ''
    if any(value in title_text for value in ('captcha','access denied','attention required','проверка безопасности','доступ запрещён')):raise SourceError('access_restricted')
    root=html.find('article') or known_root or html.find('main')
    if not root:raise SourceError('article_missing')
    title=root.find('h1') or html.find('h1')
    if not title:raise SourceError('title_missing')
    title=title.get_text(' ',strip=True)[:200]
    for tag in root.find_all(['script','style','nav','footer','aside','form']):tag.decompose()
    content=root.get_text(' ',strip=True)
    if not content.strip() or len(content)<20:raise SourceError('empty_content')
    return {'title':title,'content':content[:16000],'html':body,'url':address}
