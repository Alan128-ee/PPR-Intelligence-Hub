"""Только подтверждённый ручной сбор. Одна очередь, общий несбрасываемый бюджет."""
import hashlib,json,re
from datetime import date,datetime,timedelta,timezone
from time import time
from uuid import uuid4,uuid5,NAMESPACE_URL
from urllib.parse import urlsplit
from sqlalchemy import select
from backend import db
from backend.config import TOPICS,today,REDIS_URL
from backend.models import Setting
from backend.models_jobs import Job
from backend.models_live import LiveCall,LiveBudget
from backend.live_pilot import PilotClient,PilotDenied,lock_budget,MANUAL_RUN_LIMIT_MICRO,UncertainCall
from backend.shared import fail


def enabled(d):
    flag=d.get(Setting,'manual_paid_enabled');b=d.get(LiveBudget,1);provider=d.get(Setting,'provider:deepseek')
    return bool(flag and flag.value.get('enabled') and b and provider and provider.value.get('encrypted_secret'))


def recovery_state(job):
    cp=job.checkpoint or {};payload=job.payload or {}
    try:
        valid=(cp.get('version')==2 and type(cp['budget_start_micro']) is int and
            type(cp['budget_limit_micro']) is int and cp['budget_limit_micro']-cp['budget_start_micro']==MANUAL_RUN_LIMIT_MICRO and
            cp['budget_start_micro']>=0 and date.fromisoformat(payload['date_from'])<=date.fromisoformat(payload['date_to']) and
            all(isinstance(cp[k],list) and all(isinstance(v,str) for v in cp[k]) for k in ['seen','found','topics','completed','searched']) and
            0<=job.counts.get('saved',0)<=30)
    except (KeyError,TypeError,ValueError):valid=False
    interrupted=job.status in ('partial','failed') and (job.result.get('stop_reason')=='provider_error' or not valid)
    return {'checkpoint_valid':bool(valid),'can_resume':bool(interrupted and valid),'can_restart':bool(interrupted and not valid),
        'reason':'Период или позиции старой задачи не сохранены; нужен новый подтверждённый ручной запуск.' if interrupted and not valid else ''}


def enqueue_manual(start,end,replace_job_id=None):
    from backend.jobs import job_record
    if not REDIS_URL:fail(503,'QUEUE_UNAVAILABLE','Для платного сбора необходима очередь Redis и ручной worker.')
    key=f'manual:{today()}:{start}:{end}'
    if replace_job_id:key+=':restart:'+replace_job_id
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
        if d.scalar(select(LiveCall.id).where(LiveCall.status=='reserved').limit(1)):
            fail(409,'PAID_UNCERTAIN','Есть незавершённый вызов. Новые расходы заблокированы.')
        pending=list(d.scalars(select(Job).where(Job.paid.is_(True),Job.status.in_(['queued','running']))))
        if len(pending)>=4:fail(429,'QUEUE_FULL','Очередь платного сбора заполнена.')
        if d.scalar(select(Job.id).where(Job.paid.is_(True),Job.created>time()-30).limit(1)):
            fail(429,'RATE_LIMITED','Подождите 30 секунд перед следующим запуском.')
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
    counts={'found':0,'checked':0,'rejected':0,'duplicates':0,'saved':0,'topics':0,'searches':0};errors=[];started=False;stop_reason='sources_exhausted';search_stop=None;http=None;sources=[];source_state={};rejections={};search_state={}
    def cancelled():
        with db.Sessions() as d:
            flag=d.get(Setting,'manual_paid_enabled')
            return d.get(Job,identifier).cancellation_requested or not flag or not flag.value.get('enabled')
    def checkpoint(value):
        return {**value,'version':2,'seen':list(seen),'found':list(found),'topics':list(topics_checked),'completed':list(completed),'searched':list(searched),'search_state':dict(search_state),'source_state':dict(source_state),'rejections':dict(rejections)}
    def progress(stage):
        with db.Sessions.begin() as d:
            j=d.get(Job,identifier);j.checkpoint=checkpoint(j.checkpoint);j.stage=stage;j.counts=dict(counts);j.updated=time();j.lease_until=time()+600
    with db.Sessions.begin() as d:
        budget=lock_budget(d);job=d.get(Job,identifier)
        if not job or job.status!='queued' or job.cancellation_requested:return
        if not enabled(d) or d.scalar(select(LiveCall.id).where(LiveCall.status=='reserved').limit(1)):
            job.status=job.stage='failed';job.errors=['Платный запуск заблокирован.'];return
        job.status='running';job.stage='collecting';job.lease_until=time()+600
        start,end=job.payload['date_from'],job.payload['date_to'];run_limit=budget.charged_micro+MANUAL_RUN_LIMIT_MICRO
        if job.checkpoint.get('budget_limit_micro'):
            if not recovery_state(job)['checkpoint_valid']:
                job.status=job.stage='failed';job.errors=['Повреждённый checkpoint: требуется новый ручной запуск.'];return
            run_limit=job.checkpoint['budget_limit_micro'];counts.update(job.counts)
        else:job.checkpoint={'budget_start_micro':budget.charged_micro,'budget_limit_micro':run_limit,'version':2,'seen':[],'found':[],'topics':[],'completed':[],'searched':[]}
        saved_checkpoint=dict(job.checkpoint);budget.sealed=False;started=True
    try:
        client=client or PilotClient(authorized=True,budget_limit_micro=run_limit,kind_prefix='manual')
        seen=set(saved_checkpoint.get('seen',[]));found=set(saved_checkpoint.get('found',[]));topics_checked=set(saved_checkpoint.get('topics',[]));completed=set(saved_checkpoint.get('completed',[]));searched=set(saved_checkpoint.get('searched',[]))
        from backend.source_reader import active_sources,SourceHttp,SourceError,discover,read_publication
        sources=active_sources()
        allowed_hosts=SOURCE_HOSTS|{urlsplit(v.section_url).hostname for v in sources}
        http=source_http or SourceHttp(allowed_hosts)
        source_state=dict(saved_checkpoint.get('source_state',{}));rejections=dict(saved_checkpoint.get('rejections',{}))
        counts.setdefault('sources_checked',0);counts.setdefault('sources_failed',0)
        def reject(reason):
            counts['rejected']+=1;rejections[reason]=rejections.get(reason,0)+1
        search_state=dict(saved_checkpoint.get('search_state',{'in_round':0,'new_urls':0,'stale_rounds':0}))
        def canonical(value):
            try:
                p=urlsplit(normalized_url(value));return 'https://'+p.netloc+p.path+('?' +p.query if p.query else '')
            except (ValueError,TypeError):return None
        def search_candidates():
            nonlocal search_stop
            for topic,query in search_plan(start,end):
                if cancelled() or counts['saved']>=30:return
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
                    if address and address not in found:found.add(address);counts['found']+=1;new_urls+=1
                if fresh:
                    search_state['in_round']+=1;search_state['new_urls']+=new_urls
                    if search_state['in_round']>=9:
                        search_state['stale_rounds']=search_state['stale_rounds']+1 if search_state['new_urls']==0 else 0
                        search_state['in_round']=search_state['new_urls']=0
                progress('collecting')
                for entry in entries:
                    if cancelled() or counts['saved']>=30:return
                    if canonical(entry.get('url','')) not in completed:yield entry
                    else:counts['duplicates']+=1
                if search_state['stale_rounds']>=2:
                    search_stop='search_stagnation';return
        def candidates():
            # Все активные проверенные источники обходятся раньше платного поиска.
            for source in sources:
                if cancelled() or counts['saved']>=30:return
                state=source_state.get(source.id)
                if state and state.get('complete'):continue
                if state is None:
                    counts['sources_checked']+=1;topics_checked.add(source.topic);counts['topics']=len(topics_checked)
                    try:urls=discover(http,source)
                    except SourceError as error:
                        counts['sources_failed']+=1
                        source_state[source.id]={'complete':True,'error':error.code,'urls':[]};progress('collecting');continue
                    source_state[source.id]={'complete':False,'urls':urls}
                for value in source_state[source.id]['urls']:
                    if cancelled() or counts['saved']>=30:return
                    address=canonical(value)
                    if address and address not in found:found.add(address);counts['found']+=1
                    progress('collecting')
                    if address in completed:counts['duplicates']+=1;continue
                    yield {'url':value,'source_id':source.id}
                source_state[source.id]['complete']=True;progress('collecting')
            if counts['saved']<30 and not cancelled():
                yield from search_candidates()
        def process(entry):
            url=canonical(entry.get('url',''))
            if not url:reject('unsafe_url');return
            parsed=urlsplit(url)
            if parsed.hostname not in allowed_hosts or parsed.scheme not in ('http','https') or parsed.username or parsed.password:reject('unapproved_host');return
            url='https://'+parsed.netloc+parsed.path+('?'+parsed.query if parsed.query else '')
            if url in seen:counts['duplicates']+=1;return
            counts['checked']+=1;progress('verifying')
            try:fetched=read_publication(http,url)
            except SourceError as error:reject(error.code);return
            final=canonical(fetched.get('url',url))
            if not final or urlsplit(final).hostname not in allowed_hosts:reject('unapproved_host');return
            if final!=url and final in seen:counts['duplicates']+=1;return
            url=final;parsed=urlsplit(url)
            content=fetched.get('content','')
            # Ограничение доступа уже проверено по заголовку страницы в
            # read_publication. Слова из служебных скриптов/подвала не должны
            # отбрасывать публичную статью (так устроены, например, страницы ФАС).
            if not isinstance(content,str) or not content.strip():reject('empty_content');return
            day=publication_day(content,fetched.get('html'),source_url=url)
            if not day or not start<=day.isoformat()<=end:
                reject('date_missing' if not day else 'date_outside_period');return
            fingerprint=hashlib.sha256((url+content).encode()).hexdigest()
            with db.Sessions() as d:
                prior=d.get(Setting,'live_pilot_news');previous=prior.value.get('items',[]) if prior else []
            if any(v.get('source_content_hash')==fingerprint for v in previous):counts['duplicates']+=1;return
            if cancelled():return
            progress('analyzing')
            from backend.manual_analysis import analyze
            try:actual_topic,validated=analyze(client,day,content)
            except (ValueError,KeyError,TypeError,IndexError) as error:
                if isinstance(error,PilotDenied):raise
                reject('analysis_invalid');return
            normalize=lambda value:' '.join(value.split())
            if any(normalize(v['summary'])==normalize(validated.summary) and v['publication_date']==day.isoformat() for v in previous):counts['duplicates']+=1;return
            event={'id':str(uuid5(NAMESPACE_URL,url+':'+day.isoformat())),'mode':'LIVE','topic':actual_topic,
                'title':str(fetched.get('title') or entry.get('title') or 'Публикация источника')[:200],
                'summary':validated.summary,'publication_date':day.isoformat(),'version':1,'score':validated.score(),
                'status':'published' if validated.score()>=40 else 'filtered','products':[],'important':False,'calendar':None,'comparison':None,
                'source_content_hash':fingerprint,'evidence':[{'id':'source','url':url,'name':parsed.hostname,'date':day.isoformat(),'claim':validated.summary}],
                'analysis':{'conclusion':'Подтверждённый фрагмент: '+validated.summary,'scores':list(validated.scores),
                'limitations':'Один источник. Независимого подтверждения нет. Дополнительные выводы и сроки не подтверждены.'}}
            with db.Sessions.begin() as d:
                record=d.get(Setting,'live_pilot_news');values=list(record.value.get('items',[])) if record else []
                values=[v for v in values if v['id']!=event['id']];values.append(event)
                d.merge(Setting(key='live_pilot_news',value={'items':values,'coverage':'Ручной ограниченный сбор; отсутствие данных не означает отсутствие событий.'}))
                counts['saved']+=1;completed.add(url);seen.add(url)
                j=d.get(Job,identifier);j.checkpoint=checkpoint(j.checkpoint);j.counts=dict(counts)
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
        stop_reason='target_reached' if counts['saved']>=30 else 'cancelled' if cancelled() else search_stop or 'sources_exhausted'
    except Exception as error:
        stop_reason='budget_exhausted' if isinstance(error,PilotDenied) and 'Жёсткий лимит' in str(error) else 'provider_error'
        errors.append(str(error) if isinstance(error,PilotDenied) else 'Сбор остановлен; проверенные результаты сохранены. Подробности скрыты.')
    finally:
        if started:
            if http is not None and source_http is None:http.close()
            with db.Sessions.begin() as d:
                budget=lock_budget(d);budget.sealed=True;j=d.get(Job,identifier)
                j.status=j.stage='cancelled' if j.cancellation_requested else 'partial';j.counts=counts;j.errors=errors
                reasons={'date_missing':'Дата публикации не подтверждена','date_outside_period':'Дата вне выбранного периода','analysis_invalid':'Схема, тема, ссылка или цитата анализа не прошла проверку','unsafe_url':'Небезопасный URL','unapproved_host':'Домен не разрешён','article_missing':'На странице не найден материал статьи','title_missing':'Не подтверждён заголовок','article_format':'Неподдерживаемый формат страницы','robots_denied':'Чтение запрещено robots.txt','access_restricted':'Доступ ограничен источником','empty_content':'Нет текста публикации','timeout':'Таймаут страницы','network':'Страница недоступна','unsafe_dns':'Небезопасный DNS-адрес','encoding':'Кодировка источника не подтверждена','crawl_policy':'Источник требует слишком редких запросов для текущего запуска'}
                def explain(key):return reasons.get(key,'Источник ответил HTTP '+key[5:] if key.startswith('http_') else 'Ошибка чтения источника: '+key)
                j.result={'mode':'LIVE','rejection_reasons':[{'reason':explain(key),'count':value} for key,value in sorted(rejections.items())],'source_failures':[{'source_id':key,'reason':explain(value.get('error'))} for key,value in source_state.items() if value.get('error')],'topics_checked':counts['topics'],'warnings':(['Нет активных проверенных внешних источников; выполнен только ограниченный дополнительный поиск.'] if not sources else [])+(['Запросы с неизвестным исходом пропущены без повторной оплаты: '+str(counts.get('uncertain',0))] if counts.get('uncertain',0) else []),'stop_reason':stop_reason,'stop_message':{'target_reached':'Достигнут лимит 30 публикаций.','search_stagnation':'Два полных обхода источников не дали новых URL; повторяющийся поиск остановлен.','sources_exhausted':'Исчерпан план поиска по разрешённым источникам и дням периода; полнота интернета не гарантируется.','cancelled':'Сбор отменён или доступ отозван.','budget_exhausted':'Остатка бюджета $0.50 недостаточно для следующего запроса.','provider_error':'Сбор остановлен из-за ошибки провайдера; результаты сохранены.'}[stop_reason],'budget_usd':0.50,'spent_usd':max(0,budget.charged_micro-j.checkpoint.get('budget_start_micro',0))/1000000};j.payload={'date_from':start,'date_to':end};j.updated=time();j.lease_until=None
                d.merge(Setting(key='last_live_refresh',value={'at':datetime.now(timezone.utc).isoformat(),'status':j.status,'mode':'LIVE','date_from':start,'date_to':end,'counts':dict(counts)}))


def resume_manual(identifier):
    with db.Sessions.begin() as d:
        budget=lock_budget(d);job=d.get(Job,identifier)
        if not job or not job.paid or job.kind!='manual_refresh':fail(404,'NOT_FOUND','Ручная задача не найдена.')
        if job.status not in ('partial','failed') or job.result.get('stop_reason') not in ('provider_error',):
            fail(409,'NOT_RESUMABLE','Задача не требует продолжения после сбоя.')
        if not enabled(d) or not recovery_state(job)['can_resume']:
            fail(409,'NOT_RESUMABLE','Нет безопасного checkpoint; прежнюю задачу нельзя продолжить автоматически.')
        if budget.charged_micro>=job.checkpoint['budget_limit_micro']:fail(409,'BUDGET_EXHAUSTED','Бюджет исходной задачи исчерпан.')
        if d.scalar(select(Job.id).where(Job.paid.is_(True),Job.status.in_(['running','queued']))):fail(409,'BUSY','Другая платная задача активна.')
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
    return enqueue_manual(start,end,replace_job_id=identifier)
