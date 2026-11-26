"""Проверяемое планирование поиска и резервное чтение для ручного LIVE."""
import json

from backend.config import TOPICS
from backend.live_batch import chat_payload
from backend.publication import parse, publication_day


def discover_with_web_tools(client, start, end, catalog, unresolved, round_number, previous_queries,
        confirmed_by_topic=None):
    """Один ограниченный раунд, в котором DeepSeek сам ищет и открывает страницы."""
    task = json.dumps({
        'schema_version': 'deepseek-web-discovery-v2',
        'period': {'from': start, 'to': end},
        'round': round_number,
        'minimum_confirmed_goal': 5,
        'target_confirmed_goal': 15,
        'maximum_publications': 30,
        'confirmed_by_topic': confirmed_by_topic or {topic: 0 for topic in TOPICS},
        'catalog_orientation': catalog[:24],
        'previous_queries': previous_queries[-32:],
        'unresolved_candidates': [
            {'url': item.get('url'), 'title': item.get('title'), 'reason': item.get('reason')}
            for item in unresolved[:12]
        ],
        'instructions': (
            'Самостоятельно используй веб-поиск DeepSeek. Приоритет — российский рынок: российские СМИ, '
            'официальные государственные источники, конкуренты ППР и отраслевые публикации. Формируй преимущественно '
            'русскоязычные запросы по ППР, топливному рынку, конкурентам и законодательству за период; не повторяй previous_queries. '
            'Сначала восполняй темы с минимальным значением confirmed_by_topic. Иностранный источник используй только, когда публикация '
            'явно и проверяемо относится к российскому рынку, российским компаниям или бизнесу ППР; полезные международные материалы с такой связью не исключай. '
            'открывай релевантные страницы. Для каждого unresolved_candidates найди альтернативную публикацию '
            'о том же событии на другом публичном домене с проверяемой датой; не возвращай исходный URL как замену. '
            'Пять подтверждённых публикаций — только минимальная приемлемость, не условие остановки. После пяти '
            'продолжай искать новые уникальные публикации до цели 15, особенно по недопокрытым темам. '
            'Не придумывай ссылки, даты и факты. Каталог — ориентир, а не ограничение.'),
    }, ensure_ascii=False)
    payload = {
        'model': 'deepseek-flash',
        'messages': [{'role': 'user', 'content': task}],
        'max_tokens': 1200,
        'thinking': {'type': 'disabled'},
        'tools': [{'type': 'deepseek_web_search'}, {'type': 'deepseek_read_url'}],
        'tool_choice': 'auto',
        'safety_check': {'level': 'high'},
        'stream': False,
    }
    answer = client.request('/chat/completions', payload)
    choice = answer['choices'][0]
    message = choice.get('message')
    if not isinstance(message, dict):
        raise ValueError('web_discovery_message')
    # DeepSeek может завершить текст по max_tokens уже после успешных серверных
    # Search/Read. Их структурированные результаты пригодны независимо от
    # обрезанного свободного текста; пустой обрезанный ответ по-прежнему ошибка.
    if choice.get('finish_reason') != 'stop' and not (
            message.get('server_tool_calls') or message.get('annotations')):
        raise ValueError('web_discovery_truncated')
    queries=[];candidates=[];tool_calls=0;failed_calls=0
    for step in message.get('server_tool_calls') or []:
        if not isinstance(step,dict):continue
        for call in step.get('calls') or []:
            if not isinstance(call,dict):continue
            tool_calls+=1
            if call.get('status')!='completed':failed_calls+=1;continue
            action=call.get('action') or {}
            if action.get('type')=='search':
                for query in action.get('queries') or []:
                    query=' '.join(str(query).split())
                    if 1<=len(query)<=128 and query not in queries:queries.append(query)
                for source in call.get('sources') or []:
                    if isinstance(source,dict):candidates.append({key:source.get(key) for key in ('url','title','snippet','published_at')})
            page=call.get('page')
            if isinstance(page,dict) and page.get('url'):
                candidates.append({'url':page.get('url'),'title':page.get('title'),'snippet':'','published_at':page.get('published_at')})
    for annotation in message.get('annotations') or []:
        value=annotation.get('url_citation') if isinstance(annotation,dict) else None
        if isinstance(value,dict) and value.get('url'):
            candidates.append({'url':value.get('url'),'title':value.get('title'),'snippet':'','published_at':None})
    unique={}
    for item in candidates:
        if isinstance(item.get('url'),str):unique.setdefault(item['url'],item)
    return {'queries':queries[:9],'candidates':list(unique.values())[:50],
            'tool_calls':tool_calls,'failed_calls':failed_calls}


def plan_queries(client, start, end, unresolved):
    """DeepSeek выбирает запросы, но ответ проходит строгую локальную схему."""
    candidates = [
        {'title': str(item.get('title') or '')[:160], 'reason': str(item.get('reason') or '')[:40]}
        for item in unresolved[:8]
    ]
    task = json.dumps({
        'schema_version': 'manual-discovery-v1',
        'period': {'from': start, 'to': end},
        'goal': 'Найти новые публикации по ППР, топливному рынку, конкурентам и законодательству. Для неразобранных страниц найти независимое подтверждение того же события.',
        'unresolved_candidates': candidates,
        'instructions': 'Верни объект ровно с полем queries. queries — от 1 до 6 объектов ровно с полями topic и query. topic: company, fuel, competitors или law. query — короткий поисковый запрос до 128 символов с датами периода; не выдумывай URL и факты.',
        'response_example': {'queries': [{'topic': 'fuel', 'query': 'цены на дизельное топливо ноябрь 2026'}]},
    }, ensure_ascii=False)
    answer = client.request('/chat/completions', chat_payload('deepseek-flash', task, 500))
    choice = answer['choices'][0]
    if choice.get('finish_reason') != 'stop':
        raise ValueError('discovery_truncated')
    value = json.loads(choice['message']['content'])
    if set(value) != {'queries'} or not isinstance(value['queries'], list) or not 1 <= len(value['queries']) <= 6:
        raise ValueError('discovery_schema')
    result = []
    for item in value['queries']:
        if not isinstance(item, dict) or set(item) != {'topic', 'query'} or item['topic'] not in TOPICS:
            raise ValueError('discovery_item')
        query = ' '.join(str(item['query']).split())
        if not 1 <= len(query) <= 128:
            raise ValueError('discovery_query')
        result.append((item['topic'], query))
    return result


def fetch_publication(client, url, published_at=None):
    """Резервный Fetch не считается доказательством без даты и текста."""
    value = client.request('/v1/tools/fetch', {'url': url})
    if not isinstance(value, dict):
        raise ValueError('fetch_schema')
    content = value.get('content')
    if not isinstance(content, str) or len(content.strip()) < 20:
        raise ValueError('fetch_content')
    content = content[:16000]
    content_day = publication_day(content, source_url=url)
    metadata_day = parse(str(published_at)) if published_at else None
    # Дата, извлечённая из текста оригинальной страницы, сильнее агрегированной
    # метадаты веб-инструмента. Конфликт не делает дату неизвестной: backend
    # использует оригинал и отдельно помечает расхождение.
    conflict=bool(content_day and metadata_day and content_day != metadata_day)
    day = content_day or metadata_day
    if day is None:
        raise ValueError('fetch_date')
    title = value.get('title')
    return {'url': url, 'content': content, 'html': None,
            'title': str(title)[:200] if isinstance(title, str) else None,
            'day': day, 'date_evidence': 'deepseek_fetch_content_over_metadata' if conflict else
                'deepseek_fetch_content' if content_day else 'deepseek_page_metadata',
            'date_conflict': conflict}
