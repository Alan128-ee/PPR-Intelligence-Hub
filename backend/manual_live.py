"""Подтверждённый параллельный ручной сбор с отдельным бюджетом каждой задачи."""
import hashlib,json,re,traceback
from datetime import date,datetime,timedelta,timezone
from time import time
from uuid import uuid4,uuid5,NAMESPACE_URL
from urllib.parse import urlsplit
from sqlalchemy import select,text
from backend import db
from backend.config import TOPICS,today,REDIS_URL
from backend.models import Setting
from backend.models_jobs import Job
from backend.models_live import LiveBudget
from backend.live_pilot import PilotClient,PilotDenied,lock_budget,MANUAL_RUN_LIMIT_MICRO,UncertainCall
from backend.shared import fail

MIN_CONFIRMED_PUBLICATIONS=5
TARGET_CONFIRMED_PUBLICATIONS=15
MAX_PUBLICATIONS=30
MAX_WEB_ROUNDS=8
MAX_SEARCH_QUERIES=32
MAX_PENDING_PAID_JOBS=8

RUSSIAN_MARKET_MARKERS=(
    'росси', 'russia', 'russian', 'rusia', 'ппр', 'petrol plus',
    'передовые платежные решения', 'рубл', 'росстат', 'минэнерго',
    'банк россии', 'фас россии', 'роснефт', 'газпром нефть')


def russian_market_evidence(host,content):
    """Иностранный домен принимается лишь с явной связью с российским рынком."""
    host=(host or '').lower().rstrip('.')
    if host.endswith(('.ru','.su','.рф')):return 'russian_domain'
    normalized=' '.join(str(content or '').lower().split())
    return next((marker for marker in RUSSIAN_MARKET_MARKERS if marker in normalized),None)


def duplicate_event_key(title):
    """Консервативный ключ одного нормативного акта на разных сайтах."""
    normalized=' '.join(str(title or '').lower().replace('ё','е').split())
    kind=re.search(r'(постановление правительства (?:рф|российской федерации)|федеральный закон|приказ)',normalized)
    number=re.search(r'(?:№|\bn\b)\s*([0-9]+(?:[-/][0-9a-zа-я]+)?)',normalized)
    if not kind or not number:return None
    canonical_kind=' '.join(kind.group(1).split())
    canonical_kind=canonical_kind.replace('постановление правительства российской федерации','постановление правительства рф')
    return canonical_kind+':'+number.group(1)


def enabled(d):
    flag=d.get(Setting,'manual_paid_enabled');b=d.get(LiveBudget,1);provider=d.get(Setting,'provider:deepseek')
    return bool(flag and flag.value.get('enabled') and b and provider and provider.value.get('encrypted_secret'))


def recovery_state(job):
    cp=job.checkpoint or {};payload=job.payload or {}
    try:
        valid=(cp.get('version') in (2,3) and type(cp['budget_start_micro']) is int and
            type(cp['budget_limit_micro']) is int and cp['budget_limit_micro']-cp['budget_start_micro']==MANUAL_RUN_LIMIT_MICRO and
            cp['budget_start_micro']>=0 and date.fromisoformat(payload['date_from'])<=date.fromisoformat(payload['date_to']) and
            all(isinstance(cp[k],list) and all(isinstance(v,str) for v in cp[k]) for k in ['seen','found','topics','completed','searched']) and
            0<=job.counts.get('saved',0)<=30 and
            (cp.get('version')==2 or type(cp.get('spent_micro')) is int and 0<=cp['spent_micro']<=MANUAL_RUN_LIMIT_MICRO))
    except (KeyError,TypeError,ValueError):valid=False
    interrupted=job.status in ('partial','failed') and (job.result.get('stop_reason')=='provider_error' or not valid)
    return {'checkpoint_valid':bool(valid),'can_resume':bool(interrupted and valid),'can_restart':bool(interrupted and not valid),
        'reason':'Период или позиции старой задачи не сохранены; нужен новый подтверждённый ручной запуск.' if interrupted and not valid else ''}


def enqueue_manual(start,end,replace_job_id=None,idempotency_key=None):
    from backend.jobs import job_record
    if not REDIS_URL:fail(503,'QUEUE_UNAVAILABLE','Для платного сбора необходима очередь Redis и ручной worker.')
    token=idempotency_key or ('restart:'+replace_job_id if replace_job_id else str(uuid4()))
    if not isinstance(token,str) or not 1<=len(token)<=128:
        fail(422,'INVALID_IDEMPOTENCY_KEY','Неверный идентификатор запуска.')
    key=f'manual:{today()}:{start}:{end}:'+hashlib.sha256(token.encode()).hexdigest()[:24]
    with db.Sessions.begin() as d:
        budget=lock_budget(d)
        if not enabled(d):fail(409,'PAID_DISABLED','Ручной платный сбор пока не подключён или общий лимит исчерпан.')
        if replace_job_id:
            replaced=d.get(Job,replace_job_id)
            if not replaced or not replaced.paid or replaced.kind!='manual_refresh' or not recovery_state(replaced)['can_restart']:
                fail(409,'NOT_RESTARTABLE','Эта задача не требует нового запуска вместо checkpoint.')
        old=d.scalar(select(Job).where(Job.dataset=='DEMO',Job.kind=='manual_refresh',Job.idempotency_key==key))
        if old:
            # Возвращаем карточку старой задачи с recovery, не ставим новую оплату в очередь.
            return old.id
        pending=list(d.scalars(select(Job).where(Job.paid.is_(True),Job.status.in_(['queued','running']))))
        if len(pending)>=MAX_PENDING_PAID_JOBS:fail(429,'QUEUE_FULL','Одновременно допускается не более восьми платных задач.')
        job=Job(id=str(uuid4()),dataset='DEMO',kind='manual_refresh',idempotency_key=key,paid=True,status='queued',stage='queued',
            created=time(),updated=time(),payload={'date_from':str(start),'date_to':str(end)},counts={},checkpoint={},result={},errors=[])
        d.add(job);identifier=job.id
    from backend.workers import manual_refresh
    try:manual_refresh.apply_async(args=[identifier],queue='manual-live',retry=False)
    except Exception:
        with db.Sessions.begin() as d:
            job=d.get(Job,identifier);job.status=job.stage='failed';job.errors=['Очередь недоступна. Платные вызовы не выполнялись.']
        fail(503,'QUEUE_UNAVAILABLE','Очередь недоступна; платный сбор не запущен.')
    return identifier


from backend.publication import publication_day


def search_plan(start,end):
    """Конечный план: отдельные домены/темы, затем более узкие интервалы дат."""
    queries=[('company','site:petrolplus.ru новости ППР'),
        ('fuel','site:rosstat.gov.ru топливо бензин дизель'),
        ('competitors','site:kartline.ru топливные карты'),
        ('law','site:cbr.ru платежи законодательство'),
        ('company','site:petrolplus.ru изменения сервисов'),
        ('fuel','site:rosstat.gov.ru цены нефтепродуктов'),
        ('competitors','site:cardex.ru топливные карты'),
        ('competitors','site:masters.ru топливные карты'),
        ('law','site:cbr.ru нормативные акты платежи')]
    first,last=date.fromisoformat(start),date.fromisoformat(end)
    for topic,query in queries:
        yield topic,query+' after:'+str(first-timedelta(days=1))+' before:'+str(last+timedelta(days=1))


def execute(identifier,client=None,source_http=None):
    from backend.live_pilot import SOURCE_HOSTS
    from backend.public_data import dataset
    from backend.collectors import normalized_url
    counts={'found':0,'checked':0,'rejected':0,'unverified':0,'duplicates':0,'saved':0,'topics':0,'searches':0,'provider_fetches':0};errors=[];started=False;stop_reason='sources_exhausted';search_stop=None;http=None;sources=[];source_state={};rejections={};search_state={}
    def cancelled():
        with db.Sessions() as d:
            flag=d.get(Setting,'manual_paid_enabled')
            return d.get(Job,identifier).cancellation_requested or not flag or not flag.value.get('enabled')
    def checkpoint(value):
        return {**value,'version':3,'spent_micro':value.get('spent_micro',0),'seen':sorted(seen),'found':sorted(found),'topics':sorted(topics_checked),'completed':sorted(completed),'searched':sorted(searched),'search_state':dict(search_state),'source_state':dict(source_state),'rejections':dict(rejections),'unverified':[unverified[key] for key in sorted(unverified)]}
    def progress(stage):
        with db.Sessions.begin() as d:
            j=d.get(Job,identifier);j.checkpoint=checkpoint(j.checkpoint);j.stage=stage;j.counts=dict(counts);j.updated=time();j.lease_until=time()+600
    with db.Sessions.begin() as d:
        budget=lock_budget(d);job=d.get(Job,identifier)
        if not job or job.status!='queued' or job.cancellation_requested:return
        if not enabled(d):
            job.status=job.stage='failed';job.errors=['Платный запуск заблокирован.'];return
        job.status='running';job.stage='collecting';job.lease_until=time()+600
        start,end=job.payload['date_from'],job.payload['date_to'];run_limit=budget.charged_micro+MANUAL_RUN_LIMIT_MICRO
        if job.checkpoint.get('budget_limit_micro'):
            if not recovery_state(job)['checkpoint_valid']:
                job.status=job.stage='failed';job.errors=['Повреждённый checkpoint: требуется новый ручной запуск.'];return
            run_limit=job.checkpoint['budget_limit_micro'];counts.update(job.counts)
        else:job.checkpoint={'budget_start_micro':budget.charged_micro,'budget_limit_micro':run_limit,'spent_micro':0,'version':3,'seen':[],'found':[],'topics':[],'completed':[],'searched':[]}
        saved_checkpoint=dict(job.checkpoint);budget.sealed=False;started=True
    try:
        client=client or PilotClient(authorized=True,kind_prefix='manual',job_id=identifier,
            run_limit_micro=MANUAL_RUN_LIMIT_MICRO)
        seen=set(saved_checkpoint.get('seen',[]));found=set(saved_checkpoint.get('found',[]));topics_checked=set(saved_checkpoint.get('topics',[]));completed=set(saved_checkpoint.get('completed',[]));searched=set(saved_checkpoint.get('searched',[]))
        deepseek_only=source_http is None
        from backend.models import Source
        if deepseek_only:
            with db.Sessions() as d:
                sources=list(d.scalars(select(Source).where(Source.dataset.in_(['DEMO','LIVE'])).order_by(Source.topic,Source.id)))
        else:
            from backend.source_reader import active_sources
            sources=active_sources()
        allowed_hosts=SOURCE_HOSTS|{urlsplit(v.section_url).hostname for v in sources if urlsplit(v.section_url).hostname}
        if deepseek_only:http=None
        else:
            from backend.source_reader import SourceHttp,SourceError,discover,read_publication
            http=source_http
        source_state=dict(saved_checkpoint.get('source_state',{}));rejections=dict(saved_checkpoint.get('rejections',{}))
        unverified={item['url']:item for item in saved_checkpoint.get('unverified',[]) if isinstance(item,dict) and isinstance(item.get('url'),str)}
        # Если процесс оборвался внутри проверки кандидата, URL уже мог попасть
        # в found, но ещё не в completed/unverified. Возвращаем его в явный
        # список для альтернативного подтверждения, не теряя checkpoint.
        for address in sorted(found-completed):
            unverified.setdefault(address,{'url':address,'title':'','reason':'provider_fetch_error','source_id':None})
        counts['unverified']=len(unverified)
        counts.setdefault('sources_checked',0);counts.setdefault('sources_failed',0);counts['catalog_sources']=len(sources)
        confirmed_by_topic={topic:0 for topic in TOPICS}
        for topic in TOPICS:
            value=counts.get('saved_'+topic,0)
            if type(value) is int and value>=0:confirmed_by_topic[topic]=value
            counts['saved_'+topic]=confirmed_by_topic[topic]
        def reject(reason):
            counts['rejected']+=1;rejections[reason]=rejections.get(reason,0)+1
        search_state=dict(saved_checkpoint.get('search_state',{'in_round':0,'new_urls':0,'stale_rounds':0}))
        def canonical(value):
            try:
                p=urlsplit(normalized_url(value));return 'https://'+p.netloc+p.path+('?' +p.query if p.query else '')
            except (ValueError,TypeError):return None
        def hold(entry,reason,url=None):
            address=url or canonical(entry.get('url',''))
            if not address:return reject(reason)
            unverified[address]={'url':address,'title':str(entry.get('title') or '')[:200],
                'reason':reason,'source_id':entry.get('source_id')}
            counts['unverified']=len(unverified)
        def approve_host(address):
            host=urlsplit(address).hostname
            if not host:return False
            # Каталог — контекст для DeepSeek, а не обязательная DNS-preflight.
            # Проверяем только домен фактически найденного кандидата: сбой
            # постороннего сайта не должен останавливать весь поиск.
            provider_hosts=getattr(client,'source_hosts',set())
            if hasattr(client,'allow_source_host') and host not in provider_hosts:
                client.allow_source_host(host)
            if host not in allowed_hosts:allowed_hosts.add(host)
            if http is not None and hasattr(http,'hosts'):http.hosts.add(host)
            return True
        def deepseek_candidates():
            nonlocal search_stop
            from backend.manual_discovery import discover_with_web_tools
            catalog=[{'name':source.name,'topic':source.topic,'domain':urlsplit(source.section_url).hostname}
                for source in sources if urlsplit(source.section_url).hostname and 'fixture.ppr.invalid' not in source.section_url]
            first_round=int(search_state.get('web_rounds_completed',0))+1
            for round_number in range(first_round,MAX_WEB_ROUNDS+1):
                if cancelled() or counts['saved']>=TARGET_CONFIRMED_PUBLICATIONS:return
                found_before=len(found)
                unresolved_before=bool(unverified)
                try:round_result=discover_with_web_tools(client,start,end,catalog,list(unverified.values()),round_number,
                    sorted(searched),dict(confirmed_by_topic))
                except UncertainCall as error:
                    counts['uncertain']=counts.get('uncertain',0)+1
                    search_state['web_rounds_completed']=round_number
                    progress('collecting')
                    continue
                except PilotDenied:raise
                except (ValueError,KeyError,TypeError,IndexError):
                    counts['web_round_errors']=counts.get('web_round_errors',0)+1
                    search_state['web_rounds_completed']=round_number
                    progress('collecting');continue
                counts['web_rounds']=counts.get('web_rounds',0)+1
                if unresolved_before:counts['alternative_search_rounds']=counts.get('alternative_search_rounds',0)+1
                counts['web_tool_calls']=counts.get('web_tool_calls',0)+round_result['tool_calls']
                counts['web_tool_failures']=counts.get('web_tool_failures',0)+round_result['failed_calls']
                entries=list(round_result['candidates'])
                for query in round_result['queries']:
                    if query in searched or len(searched)>=MAX_SEARCH_QUERIES:continue
                    searched.add(query);counts['searches']+=1
                    try:result=client.request('/v1/tools/search',{'query':query,'count':5,'need_content':False})
                    except UncertainCall:
                        counts['uncertain']=counts.get('uncertain',0)+1;continue
                    found_entries=result.get('results',[])
                    if not isinstance(found_entries,list):raise PilotDenied('PROVIDER_SCHEMA: выдача поиска не является списком.')
                    entries.extend(item for item in found_entries[:5] if isinstance(item,dict))
                for entry in entries:
                    if cancelled() or counts['saved']>=TARGET_CONFIRMED_PUBLICATIONS:return
                    address=canonical(entry.get('url',''))
                    if not address:continue
                    try:approved=approve_host(address)
                    except (PilotDenied,OSError):approved=False
                    if not approved:reject('unapproved_host');continue
                    if address not in found:found.add(address);counts['found']+=1
                    if address in completed:counts['duplicates']+=1;continue
                    yield entry
                search_state['web_rounds_completed']=round_number
                search_state['stale_rounds']=search_state.get('stale_rounds',0)+1 if len(found)==found_before else 0
                progress('collecting')
                if search_state['stale_rounds']>=2:
                    search_stop='search_exhausted';return
            search_stop='search_exhausted'
        def search_candidates():
            nonlocal search_stop
            from backend.manual_discovery import plan_queries
            planned=[]
            if isinstance(client,PilotClient) or getattr(client,'supports_discovery_planner',False):
                try:planned=plan_queries(client,start,end,list(unverified.values()))
                except UncertainCall:raise
                except PilotDenied:raise
                except Exception:
                    counts['planner_fallback']=counts.get('planner_fallback',0)+1
            queries=[]
            for item in [*planned,*search_plan(start,end)]:
                if item[1] not in {query for _,query in queries}:queries.append(item)
                if len(queries)>=9:break
            for topic,query in queries:
                if cancelled() or counts['saved']>=MAX_PUBLICATIONS:return
                try:result=client.request('/v1/tools/search',{'query':query,'count':5,'need_content':False})
                except UncertainCall as error:
                    if not error.cached:raise
                    counts['uncertain']=counts.get('uncertain',0)+1;continue
                fresh=query not in searched
                if fresh:counts['searches']+=1;searched.add(query);topics_checked.add(topic);counts['topics']=len(topics_checked)
                new_urls=0
                entries=result.get('results',[])
                if not isinstance(entries,list):raise PilotDenied('PROVIDER_SCHEMA: выдача поиска не является списком.')
                entries=[entry for entry in entries[:5] if isinstance(entry,dict)]
                for entry in entries:
                    address=canonical(entry.get('url',''))
                    if address:
                        try:approved=approve_host(address)
                        except (PilotDenied,OSError):approved=False
                        if not approved:continue
                    if address and address not in found:found.add(address);counts['found']+=1;new_urls+=1
                if fresh:
                    search_state['in_round']+=1;search_state['new_urls']+=new_urls
                    if search_state['in_round']>=9:
                        search_state['stale_rounds']=search_state['stale_rounds']+1 if search_state['new_urls']==0 else 0
                        search_state['in_round']=search_state['new_urls']=0
                progress('collecting')
                for entry in entries:
                    if cancelled() or counts['saved']>=MAX_PUBLICATIONS:return
                    if canonical(entry.get('url','')) not in completed:yield entry
                    else:counts['duplicates']+=1
            search_stop='search_exhausted'
        def candidates():
            if deepseek_only:
                yield from deepseek_candidates();return
            # Все активные проверенные источники обходятся раньше платного поиска.
            for source in sources:
                if cancelled() or counts['saved']>=MAX_PUBLICATIONS:return
                state=source_state.get(source.id)
                if state and state.get('complete'):continue
                if state is None:
                    counts['sources_checked']+=1;topics_checked.add(source.topic);counts['topics']=len(topics_checked)
                    try:urls=discover(http,source)
                    except SourceError as error:
                        counts['sources_failed']+=1
                        source_state[source.id]={'complete':True,'error':error.code,'urls':[]}
                        hold({'url':source.section_url,'title':source.name,'source_id':source.id},error.code)
                        progress('collecting');continue
                    source_state[source.id]={'complete':False,'urls':urls}
                for value in source_state[source.id]['urls']:
                    if cancelled() or counts['saved']>=MAX_PUBLICATIONS:return
                    address=canonical(value)
                    if address and address not in found:found.add(address);counts['found']+=1
                    progress('collecting')
                    if address in completed:counts['duplicates']+=1;continue
                    yield {'url':value,'source_id':source.id,'feed_date':http.feed_dates.get(value)}
                source_state[source.id]['complete']=True;progress('collecting')
            if counts['saved']<MAX_PUBLICATIONS and not cancelled():
                yield from search_candidates()
        def process(entry):
            url=canonical(entry.get('url',''))
            if not url:reject('unsafe_url');return
            parsed=urlsplit(url)
            try:approved=approve_host(url)
            except (PilotDenied,OSError):approved=False
            if not approved or parsed.hostname not in allowed_hosts or parsed.scheme not in ('http','https') or parsed.username or parsed.password:reject('unapproved_host');return
            url='https://'+parsed.netloc+parsed.path+('?'+parsed.query if parsed.query else '')
            if url in seen:counts['duplicates']+=1;return
            counts['checked']+=1;progress('verifying')
            fetched=None;read_error=None
            if deepseek_only:
                from backend.manual_discovery import fetch_publication
                try:fetched=fetch_publication(client,url,entry.get('published_at'));counts['provider_fetches']+=1
                except UncertainCall:
                    counts['uncertain']=counts.get('uncertain',0)+1
                    hold(entry,'provider_fetch_error',url);return
                except PilotDenied:raise
                except (ValueError,KeyError,TypeError,IndexError) as error:read_error=str(error)
            else:
                try:fetched=read_publication(http,url)
                except SourceError as error:read_error=error.code
            if not deepseek_only and fetched is None and read_error not in ('robots_denied','access_restricted','http_401','http_403'):
                from backend.manual_discovery import fetch_publication
                try:fetched=fetch_publication(client,url,entry.get('published_at'));counts['provider_fetches']+=1
                except UncertainCall:raise
                except PilotDenied:raise
                except (ValueError,KeyError,TypeError,IndexError):pass
            if fetched is None:hold(entry,read_error or 'article_missing',url);return
            final=canonical(fetched.get('url',url))
            if not final or urlsplit(final).hostname not in allowed_hosts:reject('unapproved_host');return
            if final!=url and final in seen:counts['duplicates']+=1;return
            url=final;parsed=urlsplit(url)
            content=fetched.get('content','')
            # Ограничение доступа уже проверено по заголовку страницы в
            # read_publication. Слова из служебных скриптов/подвала не должны
            # отбрасывать публичную статью (так устроены, например, страницы ФАС).
            if not isinstance(content,str) or not content.strip():hold(entry,'empty_content',url);return
            market_evidence=russian_market_evidence(parsed.hostname,content)
            if not market_evidence:
                reject('foreign_market_relevance_missing');return
            day=fetched.get('day') or publication_day(content,fetched.get('html'),source_url=url)
            if not deepseek_only and not day and entry.get('feed_date'):
                try:day=date.fromisoformat(entry['feed_date'])
                except (TypeError,ValueError):day=None
            if not deepseek_only and not day:
                from backend.manual_discovery import fetch_publication
                try:
                    fetched=fetch_publication(client,url);counts['provider_fetches']+=1
                    content=fetched['content'];day=fetched['day']
                except UncertainCall:raise
                except PilotDenied:raise
                except (ValueError,KeyError,TypeError,IndexError):pass
            if not day or not start<=day.isoformat()<=end:
                if not day:hold(entry,'date_missing',url)
                else:reject('date_outside_period')
                return
            fingerprint=hashlib.sha256((url+content).encode()).hexdigest()
            title=str(fetched.get('title') or entry.get('title') or 'Публикация источника')[:200]
            event_key=duplicate_event_key(title)
            with db.Sessions() as d:
                prior=d.get(Setting,'live_pilot_news');previous=prior.value.get('items',[]) if prior else []
            if any(v.get('source_content_hash')==fingerprint for v in previous):counts['duplicates']+=1;return
            if event_key and any((v.get('event_key') or duplicate_event_key(v.get('title')))==event_key for v in previous):
                counts['duplicates']+=1;return
            if cancelled():return
            progress('analyzing')
            from backend.manual_analysis import analyze
            try:actual_topic,validated=analyze(client,day,content)
            except UncertainCall:
                counts['uncertain']=counts.get('uncertain',0)+1
                hold(entry,'analysis_provider_error',url);return
            except (ValueError,KeyError,TypeError,IndexError) as error:
                if isinstance(error,PilotDenied):raise
                reject('analysis_invalid');return
            normalize=lambda value:' '.join(value.split())
            if any(normalize(v['summary'])==normalize(validated.summary) and v['publication_date']==day.isoformat() for v in previous):counts['duplicates']+=1;return
            event={'id':str(uuid5(NAMESPACE_URL,url+':'+day.isoformat())),'mode':'LIVE','topic':actual_topic,
                'title':title,
                'summary':validated.summary,'publication_date':day.isoformat(),'version':1,'score':validated.score(),
                'status':'published' if validated.score()>=40 else 'filtered','products':[],'important':False,'calendar':None,'comparison':None,
                'source_content_hash':fingerprint,'event_key':event_key,'evidence':[{'id':'source','url':url,'name':parsed.hostname,'date':day.isoformat(),'claim':validated.summary}],
                'analysis':{'conclusion':'Подтверждённый фрагмент: '+validated.summary,'scores':list(validated.scores),
                'limitations':'Один источник. Независимого подтверждения нет. Дополнительные выводы и сроки не подтверждены.'}}
            persisted=False
            with db.Sessions.begin() as d:
                if d.bind.dialect.name=='postgresql':d.execute(text('SELECT pg_advisory_xact_lock(901908)'))
                record=d.scalar(select(Setting).where(Setting.key=='live_pilot_news').with_for_update())
                values=list(record.value.get('items',[])) if record else []
                duplicate=any(v.get('source_content_hash')==fingerprint or
                    event_key and (v.get('event_key') or duplicate_event_key(v.get('title')))==event_key or
                    normalize(v.get('summary',''))==normalize(validated.summary) and v.get('publication_date')==day.isoformat()
                    for v in values)
                if duplicate:counts['duplicates']+=1
                else:
                    values=[v for v in values if v['id']!=event['id']];values.append(event)
                    d.merge(Setting(key='live_pilot_news',value={'items':values,'coverage':'Ручной ограниченный сбор; отсутствие данных не означает отсутствие событий.'}))
                    counts['saved']+=1;persisted=True
                    confirmed_by_topic[actual_topic]+=1;counts['saved_'+actual_topic]=confirmed_by_topic[actual_topic]
                    topics_checked.add(actual_topic);counts['topics']=len(topics_checked)
                completed.add(url);seen.add(url)
                unverified.pop(url,None);counts['unverified']=len(unverified)
                j=d.get(Job,identifier);j.checkpoint=checkpoint(j.checkpoint);j.counts=dict(counts)
            if persisted:
                with db.Sessions.begin() as d:dataset(d)
            progress('persisting')
        for entry in candidates():
            try:process(entry)
            except UncertainCall as error:
                if not error.cached:raise
                counts['uncertain']=counts.get('uncertain',0)+1
            address=canonical(entry.get('url',''))
            if address:completed.add(address);seen.add(address)
            progress('persisting')
        stop_reason='target_reached' if counts['saved']>=TARGET_CONFIRMED_PUBLICATIONS else 'cancelled' if cancelled() else 'minimum_not_reached' if counts['saved']<MIN_CONFIRMED_PUBLICATIONS else search_stop or 'sources_exhausted'
    except Exception as error:
        stop_reason='budget_exhausted' if isinstance(error,PilotDenied) and 'Жёсткий лимит' in str(error) else 'provider_error'
        if isinstance(error,PilotDenied):
            errors.append(str(error))
        else:
            # Локальная ошибка конвейера должна быть видна администратору, но
            # секреты/заголовки и длинные ответы провайдера в карточку не попадают.
            detail=re.sub(r'(?i)(bearer\s+|api[_-]?key[=:]\s*)\S+',r'\1[скрыто]',str(error))
            detail=re.sub(r'(?i)sk-[A-Za-z0-9_-]{12,}','[скрыто]',detail)[:240]
            frames=[f'{frame.name}:{frame.lineno}' for frame in traceback.extract_tb(error.__traceback__)
                if '/backend/' in frame.filename.replace('\\','/')][-3:]
            location=(' ['+' > '.join(frames)+']') if frames else ''
            errors.append('LOCAL_PIPELINE_ERROR: '+type(error).__name__+((': '+detail) if detail else '')+location)
    finally:
        if started:
            if http is not None and hasattr(http,'close') and source_http is None:http.close()
            with db.Sessions.begin() as d:
                budget=lock_budget(d);budget.sealed=True;j=d.get(Job,identifier)
                j.status=j.stage='cancelled' if j.cancellation_requested else 'partial';j.counts=counts;j.errors=errors
                reasons={'date_missing':'Дата публикации не подтверждена','fetch_date':'DeepSeek Fetch получил страницу, но дата не подтверждена','fetch_date_conflict':'Дата DeepSeek и дата текста страницы противоречат друг другу','provider_fetch_error':'DeepSeek Fetch временно недоступен; требуется альтернативный источник','analysis_provider_error':'Анализ DeepSeek временно недоступен; публикация не подтверждена','fetch_content':'DeepSeek Fetch не вернул проверяемый текст страницы','fetch_schema':'Ответ DeepSeek Fetch не соответствует схеме','date_outside_period':'Дата вне выбранного периода','analysis_invalid':'Схема, тема, ссылка или цитата анализа не прошла проверку','foreign_market_relevance_missing':'Иностранная публикация не содержит проверяемой связи с российским рынком или бизнесом ППР','unsafe_url':'Небезопасный URL','unapproved_host':'Домен не разрешён','article_missing':'На странице не найден материал статьи','title_missing':'Не подтверждён заголовок','article_format':'Неподдерживаемый формат страницы','robots_denied':'Чтение запрещено robots.txt','access_restricted':'Доступ ограничен источником','empty_content':'Нет текста публикации','timeout':'Таймаут страницы','network':'Страница недоступна','unsafe_dns':'Небезопасный DNS-адрес','encoding':'Кодировка источника не подтверждена','crawl_policy':'Источник требует слишком редких запросов для текущего запуска'}
                def explain(key):return reasons.get(key,'Источник ответил HTTP '+key[5:] if key.startswith('http_') else 'Ошибка чтения источника: '+key)
                pending=[{**item,'reason':explain(item['reason'])} for item in unverified.values()]
                j.result={'mode':'LIVE','discovery_mode':'deepseek_web_only' if source_http is None else 'fixture_legacy','rejection_reasons':[{'reason':explain(key),'count':value} for key,value in sorted(rejections.items())],'unverified_candidates':pending,'source_failures':[{'source_id':key,'reason':explain(value.get('error'))} for key,value in source_state.items() if value.get('error')],'topics_checked':counts['topics'],'warnings':(['Запросы с неизвестным исходом пропущены без повторной оплаты: '+str(counts.get('uncertain',0))] if counts.get('uncertain',0) else []),'stop_reason':stop_reason,'stop_message':{'target_reached':'Подтверждено 15 уникальных публикаций — целевой объём запуска достигнут.','search_exhausted':'DeepSeek исчерпал полезные уникальные направления; поиск завершён без новых подтверждённых URL.','minimum_not_reached':'После ограниченного поиска подтверждено меньше пяти публикаций; непроверенные кандидаты сохранены отдельно.','sources_exhausted':'Исчерпан ограниченный план поиска; полнота интернета не гарантируется.','cancelled':'Сбор отменён или доступ отозван.','budget_exhausted':'Остатка бюджета $0.50 недостаточно для следующего запроса.','provider_error':'Сбор остановлен из-за ошибки провайдера; результаты сохранены.'}[stop_reason],'budget_usd':0.50,'spent_usd':max(0,(j.checkpoint or {}).get('spent_micro',0))/1000000};j.payload={'date_from':start,'date_to':end};j.updated=time();j.lease_until=None
                previous_pending=d.get(Setting,'live_unverified_candidates');items=list(previous_pending.value.get('items',[])) if previous_pending else []
                known={item.get('url'):item for item in items if isinstance(item,dict) and item.get('url')}
                for item in pending:known[item['url']]={**item,'job_id':identifier,'date_from':start,'date_to':end,'status':'unverified'}
                d.merge(Setting(key='live_unverified_candidates',value={'items':list(known.values())[-100:]}))
                d.merge(Setting(key='last_live_refresh',value={'at':datetime.now(timezone.utc).isoformat(),'status':j.status,'mode':'LIVE','date_from':start,'date_to':end,'counts':dict(counts)}))


def resume_manual(identifier):
    with db.Sessions.begin() as d:
        budget=lock_budget(d);job=d.get(Job,identifier)
        if not job or not job.paid or job.kind!='manual_refresh':fail(404,'NOT_FOUND','Ручная задача не найдена.')
        if job.status not in ('partial','failed') or job.result.get('stop_reason') not in ('provider_error',):
            fail(409,'NOT_RESUMABLE','Задача не требует продолжения после сбоя.')
        if not enabled(d) or not recovery_state(job)['can_resume']:
            fail(409,'NOT_RESUMABLE','Нет безопасного checkpoint; прежнюю задачу нельзя продолжить автоматически.')
        spent=(job.checkpoint or {}).get('spent_micro')
        if spent is None:
            spent=round(float((job.result or {}).get('spent_usd',0))*1000000)
            job.checkpoint={**job.checkpoint,'spent_micro':spent,'version':3}
        if spent>=MANUAL_RUN_LIMIT_MICRO:fail(409,'BUDGET_EXHAUSTED','Бюджет исходной задачи исчерпан.')
        job.status=job.stage='queued';job.errors=[];job.cancellation_requested=False
    from backend.workers import manual_refresh
    try:manual_refresh.apply_async(args=[identifier],queue='manual-live',retry=False)
    except Exception:
        with db.Sessions.begin() as d:
            j=d.get(Job,identifier);j.status=j.stage='partial'
        fail(503,'QUEUE_UNAVAILABLE','Очередь недоступна, платный сбор не запущен.')
    return identifier


def restart_manual(identifier):
    with db.Sessions() as d:
        job=d.get(Job,identifier)
        if not job or not job.paid or job.kind!='manual_refresh' or not recovery_state(job)['can_restart']:
            fail(409,'NOT_RESTARTABLE','Эта задача не требует нового запуска.')
        parts=job.idempotency_key.split(':')
        try:
            if parts[0]!='manual':raise ValueError
            start,end=date.fromisoformat(parts[2]),date.fromisoformat(parts[3])
            if start>end or end>today():raise ValueError
        except (ValueError,IndexError):fail(409,'PERIOD_LOST','Период старой задачи неизвестен. Выберите даты и подтвердите новый запуск на главной.')
    return enqueue_manual(start,end,replace_job_id=identifier,idempotency_key='restart:'+identifier)
