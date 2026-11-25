import hashlib
import ipaddress
import json
import re
from collections import defaultdict
from datetime import date, datetime, timezone
from time import time
from urllib.parse import parse_qsl, urlencode, urljoin, urlsplit, urlunsplit
from uuid import NAMESPACE_URL, uuid5
from xml.etree import ElementTree

import httpx
from bs4 import BeautifulSoup
from sqlalchemy import select

from backend import db
from backend.ai import FakeProvider, validate
from backend.catalog import FIXTURE_HOST
from backend.collector_fixture import response
from backend.config import MODE
from backend.fixtures import event_record
from backend.jobs import tick
from backend.models import Event, EventVersion, Setting, Source
from backend.models_jobs import Article, Coverage

MAX_CANDIDATES = 30
MAX_BYTES = 262_144


def normalized_url(value):
    if any(ord(char) < 33 for char in value) or '\\' in value or len(value) > 2048:
        raise ValueError('Недопустимый адрес источника.')
    url = urlsplit(value)
    if url.scheme not in ('http', 'https') or not url.hostname or url.username or url.password or url.port not in (None, 80, 443):
        raise ValueError('Допускается только общедоступный HTTP(S) без учетных данных.')
    host = url.hostname.rstrip('.').encode('idna').decode('ascii').lower()
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        address = None
    if address is not None or not re.fullmatch(r'[a-z0-9-]+(?:\.[a-z0-9-]+)+', host) or host.endswith(
        ('.local', '.localhost', '.internal', '.test', '.onion')) or not re.search(r'\.[a-z][a-z0-9-]+$', host):
        raise ValueError('IP и локальные адреса источников запрещены.')
    query = sorted((key, val) for key, val in parse_qsl(url.query, keep_blank_values=True, max_num_fields=64)
                   if not key.lower().startswith('utm_') and key.lower() not in ('fbclid', 'gclid'))
    port = f':{url.port}' if url.port not in (None, 443 if url.scheme == 'https' else 80) else ''
    return urlunsplit((url.scheme, f'{host}{port}', url.path or '/', urlencode(query), ''))


class FixtureHttp:
    def __init__(self, handler=response):
        self.client = httpx.Client(transport=httpx.MockTransport(handler), trust_env=False, timeout=3, follow_redirects=False)

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.client.close()

    def get(self, address, types):
        for _attempt in range(4):
            address = normalized_url(address)
            if urlsplit(address).hostname != FIXTURE_HOST:
                raise ValueError('DEMO: внешняя загрузка запрещена.')
            with self.client.stream('GET', address) as result:
                if result.is_redirect:
                    address = urljoin(address, result.headers['location'])
                    continue
                result.raise_for_status()
                if result.headers.get('content-type', '').split(';')[0] not in types:
                    raise ValueError('Неподдерживаемый формат источника.')
                content = bytearray()
                for chunk in result.iter_bytes():
                    content.extend(chunk)
                    if len(content) > MAX_BYTES:
                        raise ValueError('Публикация превышает ограничение размера.')
                return address, content.decode('utf-8')
        raise ValueError('Слишком много перенаправлений.')


def feed_items(http, url):
    address, xml = http.get(url, {'application/rss+xml', 'application/xml', 'text/xml'})
    if re.search(r'<!DOCTYPE|<!ENTITY', xml, flags=re.I):
        raise ValueError('Объявления внешних сущностей запрещены.')
    root = ElementTree.fromstring(xml)
    return list(dict.fromkeys(urljoin(address, link.text.strip()) for link in root.findall('./channel/item/link') if link.text))


def evidence_id(address):
    return hashlib.sha256(address.encode()).hexdigest()[:24]


def read_article(http, url, start, end):
    address, body = http.get(url, {'text/html'})
    html = BeautifulSoup(body, 'html.parser')
    for unwanted in html.select('script,style,iframe,object,noscript'):
        unwanted.decompose()
    article = html.select_one('article')
    if not article or not article.select_one('h1') or not article.select_one('time[datetime]') or not article.select_one('[data-claim]'):
        raise ValueError('На странице не подтверждены факт и дата.')
    day = date.fromisoformat(article.select_one('time[datetime]')['datetime'])
    if not start <= day <= end:
        return None
    title = article.select_one('h1').get_text(' ', strip=True)[:200]
    claim = article.select_one('[data-claim]').get_text(' ', strip=True)[:500]
    key = article.get('data-event', '')
    if not title or not claim or not re.fullmatch(r'[a-z][a-z0-9-]{0,39}', key):
        raise ValueError('Факт не подтвержден.')
    return {'id': evidence_id(address), 'name': f'Учебная публикация: {title}', 'url': f'/api/demo/evidence/{evidence_id(address)}',
            'address': address, 'date': day.isoformat(), 'claim': claim, 'title': title, 'key': key,
            'product': article.get('data-product', ''), 'group': article.get('data-group', 'publisher')}


def digest_hash(data):
    return hashlib.sha256(json.dumps(data, ensure_ascii=False, sort_keys=True, separators=(',', ':')).encode()).hexdigest()


def save_event(database, topic, entries):
    distinct = {}
    for source_id, item in entries:
        article = database.scalar(select(Article).where(Article.dataset == MODE, Article.canonical_url == item['address']))
        if article is None:
            article = Article(id=item['id'], dataset=MODE, canonical_url=item['address'], source_id=source_id)
            database.add(article)
        article.title, article.excerpt, article.status = item['title'], item['claim'], 'verified_fixture'
        article.published_at, article.fetched_at = date.fromisoformat(item['date']), time()
        article.content_hash = digest_hash([item['title'], item['claim'], item['date']])
        distinct.setdefault((item['group'], article.content_hash), item)
    evidence = [{key: value for key, value in item.items() if key not in ('address', 'key', 'title', 'product')} for item in distinct.values()]
    first = entries[0][1]
    event_key = f'{topic}:{first["key"]}'
    event = database.scalar(select(Event).where(Event.dataset == MODE, Event.event_key == event_key))
    content_hash = digest_hash([topic, first['title'], first['product'], evidence, 'fixture-v1'])
    if event and event.content_hash == content_hash:
        return 0
    independent = len({item['group'] for item in evidence}) >= 2
    available = [item['id'] for item in evidence]
    output = FakeProvider().analyze({'claim': first['claim'], 'evidence_ids': available, 'independent': independent})
    if output.pop('mode') != MODE:
        raise ValueError('Недопустимые ссылки в результате анализа.')
    answer = validate(output, available)
    score = answer.score()
    data = {'evidence': evidence, 'products': [first['product']] if first['product'] else [], 'important': independent and score >= 80,
            'analysis': {'limitations': 'Учебный сценарий. Нет подтвержденных сведений о реальных условиях.', 'provenance': 'fixture-v1',
                         'conclusion': 'Аналитическая гипотеза: эффект для автопарка зависит от условий сценария.',
                         'recommendation': 'Проверить применимость к конкретному автопарку перед принятием решений.', 'scores': list(answer.scores)}}
    if topic == 'competitors':
        data['comparison'] = {'operator': 'Условный оператор', 'confirmed': first['claim'], 'tariff': None, 'coverage': None}
    if topic == 'law':
        data['calendar'] = {'date': '2026-12-01', 'date_type': 'effective', 'law_status': 'published', 'summary': 'Условный срок учебного сценария'}
    if not event:
        event = Event(id=str(uuid5(NAMESPACE_URL, f'DEMO:{event_key}')), dataset=MODE, event_key=event_key, version=0)
        database.add(event)
    event.topic, event.title = topic, first['title']
    event.summary, event.score, event.status = answer.summary, score, 'published'
    event.data, event.content_hash = data, content_hash
    event.publication_date = date.fromisoformat(first['date'])
    event.version += 1
    database.flush()
    database.add(EventVersion(event_id=event.id, version=event.version, snapshot=event_record(event)))
    return 1


def collect(job_id, token, payload, checkpoint):
    start, end = map(date.fromisoformat, (payload['date_from'], payload['date_to']))
    with db.Sessions() as database:
        sources = database.scalars(select(Source).where(Source.dataset == MODE, Source.enabled.is_(True),
                                   Source.status == 'fixture').order_by(Source.topic)).all()
    checked, saved = checkpoint.get('checked', 0), checkpoint.get('saved', 0)
    completed = set(checkpoint.get('sources', []))
    found=set(checkpoint.get('found_urls',[]))
    extra={name:checkpoint.get(name,0) for name in ('sources_checked','sources_failed','rejected')}
    def counts():return {'checked':checked,'saved':saved,'found':len(found),**extra}
    incomplete = checkpoint.get('incomplete', False)
    with FixtureHttp() as http:
        for source in sources:
            if source.id in completed:
                continue
            with db.Sessions.begin() as database:
                tick(database, job_id, token, 'collecting')
                previous = database.get(Coverage, (source.id, start, end))
                cursor = previous.cursor if previous and previous.reason == 'Достигнут лимит кандидатов.' else 0
            extra['sources_checked']+=1
            groups = defaultdict(list)
            try:
                urls = feed_items(http, source.section_url);found.update(urls)
                condition, reason = 'success', 'Проверен учебный источник.'
                with db.Sessions.begin() as database:
                    tick(database, job_id, token, 'verifying')
                for url in urls[cursor:]:
                    if checked >= MAX_CANDIDATES:
                        condition, reason = 'partial', 'Достигнут лимит кандидатов.'
                        break
                    with db.Sessions.begin() as database:
                        tick(database, job_id, token, 'verifying', counts=counts())
                    cursor += 1
                    checked += 1
                    try:
                        item = read_article(http, url, start, end)
                        if item:
                            groups[item['key']].append((source.id, item))
                        else:extra['rejected']+=1
                    except (httpx.HTTPError, ValueError):
                        extra['rejected']+=1
                        condition, reason = 'partial', 'Часть страниц недоступна или не содержит подтверждения.'
            except (httpx.HTTPError, ValueError, ElementTree.ParseError):
                extra['sources_failed']+=1
                condition, reason = 'failed', 'Учебный канал не прочитан.'
            with db.Sessions.begin() as database:
                tick(database, job_id, token, 'analyzing')
                for entries in groups.values():
                    saved += save_event(database, source.topic, entries)
                database.merge(Coverage(source_id=source.id, dataset=MODE, topic=source.topic,
                                        date_from=start, date_to=end, checked=cursor, cursor=cursor, updated=time(),
                                        status=condition, reason=reason))
                stored = database.get(Source, source.id)
                stored.last_checked = datetime.now(timezone.utc).isoformat()
                if condition == 'success':
                    stored.last_success = stored.last_checked
                completed.add(source.id)
                incomplete = incomplete or condition != 'success'
                tick(database, job_id, token, 'persisting', counts=counts(),
                     checkpoint={'sources': sorted(completed), 'checked': checked, 'saved': saved, 'incomplete': incomplete,'found_urls':sorted(found),**extra})
    status = 'partial' if incomplete or not sources else 'ready'
    with db.Sessions.begin() as database:
        tick(database, job_id, token, 'persisting')
        database.merge(Setting(key='last_refresh', value={'at': datetime.now(timezone.utc).isoformat(), 'status': status}))
    return status, {**counts(),'rejection_reasons':([{'reason':'Учебные страницы вне периода, недоступны либо не содержат подтверждённого факта и даты','count':extra['rejected']}] if extra['rejected'] else [])}
