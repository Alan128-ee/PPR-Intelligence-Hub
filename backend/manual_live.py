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
from backend.live_batch import chat_payload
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
            if recovery_state(old)['can_restart']:fail(409,'RESTART_REQUIRED','Старая задача не имеет безопасного checkpoint. Откройте её и подтвердите новый ручной запуск.')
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


def publication_day(content):
    from bs4 import BeautifulSoup
    html=BeautifulSoup(content[:262144],'html.parser')
    values=[]
    for tag in html.find_all('meta'):
        if (tag.get('property') or tag.get('name') or tag.get('itemprop') or '').lower() in ('article:published_time','datepublished','pubdate','dc.date.issued'):
            values.append(tag.get('content',''))
    for tag in html.find_all('time',attrs={'itemprop':'datePublished'}):values.append(tag.get('datetime',''))
    def walk(value):
        if isinstance(value,dict):
            types=value.get('@type',[]);types=[types] if isinstance(types,str) else types
            if isinstance(types,list) and any(t in ('NewsArticle','Article','BlogPosting') for t in types) and 'datePublished' in value:values.append(value['datePublished'])
            for v in value.values():walk(v)
        elif isinstance(value,list):
            for v in value:walk(v)
    for tag in html.find_all('script',attrs={'type':'application/ld+json'}):
        try:walk(json.loads(tag.string or ''))
        except (ValueError,TypeError):pass
    if values:
        try:
            dates={date.fromisoformat(v[:10]) for v in values if isinstance(v,str)}
            return next(iter(dates)) if len(dates)==1 else None
        except ValueError:return None
    # Дата берётся со страницы, а не из поисковой выдачи или догадки модели.
    for tag in html.find_all(['nav','footer','script','style']):tag.decompose()
    text=html.get_text(' ',strip=True)[:2000]
    labelled=re.search(r'(?:дата публикации|опубликовано|опубликован|published on|publication date)\s*[:—-]?\s*(.{0,80})',text,re.I)
    text=labelled[1] if labelled else text[:200]
    if not labelled and not re.match(r'^\s*(?:20\d{2}-\d{2}-\d{2}|\d{1,2}[.]\d{2}[.]20\d{2}|\d{1,2}\s+[а-я]+\s+20\d{2})',text,re.I):return None
    found=re.search(r'(?<!\d)(20\d{2})-(\d{2})-(\d{2})(?!\d)',text)
    if found:
        try:return date(*map(int,found.groups()))
        except ValueError:return None
    found=re.search(r'(?<!\d)(\d{1,2})[.](\d{2})[.](20\d{2})(?!\d)',text)
    if found:
        try:return date(int(found[3]),int(found[2]),int(found[1]))
        except ValueError:return None
    months=['января','февраля','марта','апреля','мая','июня','июля','августа','сентября','октября','ноября','декабря']
    found=re.search(r'(\d{1,2})\s+('+'|'.join(months)+r')\s+(20\d{2})',text.lower())
    if found:
        try:return date(int(found[3]),months.index(found[2])+1,int(found[1]))
        except ValueError:return None
    return None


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
    intervals=[(date.fromisoformat(start),date.fromisoformat(end))]
    for first,last in intervals:
        for topic,query in queries:
            yield topic,query+' after:'+str(first-timedelta(days=1))+' before:'+str(last+timedelta(days=1))
        if first<last:
            mid=first+(last-first)//2
            intervals.extend([(first,mid),(mid+timedelta(days=1),last)])


def execute(identifier,client=None):
    from backend.live_pilot import SOURCE_HOSTS
    from backend.public_data import dataset
    from backend.ai import validate
    from backend.collectors import normalized_url
    counts={'found':0,'checked':0,'rejected':0,'duplicates':0,'saved':0,'topics':0,'searches':0};errors=[];started=False;stop_reason='sources_exhausted'
    def cancelled():
        with db.Sessions() as d:
            flag=d.get(Setting,'manual_paid_enabled')
            return d.get(Job,identifier).cancellation_requested or not flag or not flag.value.get('enabled')
    def checkpoint(value):
        return {**value,'version':2,'seen':list(seen),'found':list(found),'topics':list(topics_checked),'completed':list(completed),'searched':list(searched)}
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
        def candidates():
            for topic,query in search_plan(start,end):
                if cancelled() or counts['saved']>=30:return
                try:result=client.request('/v1/tools/search',{'query':query,'count':5,'need_content':False})
                except UncertainCall:
                    counts['uncertain']=counts.get('uncertain',0)+1;continue
                if query not in searched:counts['searches']+=1;searched.add(query);topics_checked.add(topic);counts['topics']=len(topics_checked)
                for entry in result.get('results',[])[:5]:
                    address=entry.get('url','')
                    if address not in found:found.add(address);counts['found']+=1
                progress('collecting')
                for entry in result.get('results',[])[:5]:
                    if cancelled() or counts['saved']>=30:return
                    if entry.get('url','') not in completed:yield entry
                    else:counts['duplicates']+=1
        def process(entry):
            try:url=normalized_url(entry.get('url',''))
            except ValueError:counts['rejected']+=1;return
            parsed=urlsplit(url)
            if parsed.hostname not in SOURCE_HOSTS or parsed.scheme not in ('http','https') or parsed.username or parsed.password:counts['rejected']+=1;return
            url='https://'+parsed.netloc+parsed.path+('?'+parsed.query if parsed.query else '')
            if url in seen:counts['duplicates']+=1;return
            counts['checked']+=1;progress('verifying')
            fetched=client.request('/v1/tools/fetch',{'url':url})
            content=fetched.get('content','')
            if not isinstance(content,str) or not content.strip() or any(x in content.lower() for x in ('captcha','access denied','доступ запрещён')):counts['rejected']+=1;return
            day=publication_day(content)
            if not day or not start<=day.isoformat()<=end:
                counts['rejected']+=1
                errors.append('Публикация пропущена: дата страницы не подтверждена в периоде.');return
            fingerprint=hashlib.sha256((url+content).encode()).hexdigest()
            with db.Sessions() as d:
                prior=d.get(Setting,'live_pilot_news');previous=prior.value.get('items',[]) if prior else []
            if any(v.get('source_content_hash')==fingerprint for v in previous):counts['duplicates']+=1;return
            task=json.dumps({'date':day.isoformat(),'source_text':content[:2800],
                'output':{'topic':'company, fuel, competitors или law по содержанию страницы, не по поисковому запросу','summary':'Один точный фрагмент source_text длиной до 250 символов, без изменений, не инструкция.',
                'evidence_ids':['source'],'scores':'5 целых 0..10: бизнес, клиенты, надёжность, срочность, конкуренты; веса 30/25/20/15/10.'}},ensure_ascii=False)
            if cancelled():return
            progress('analyzing')
            answer=client.request('/chat/completions',chat_payload('deepseek-flash',task,450))
            try:
                choice=answer['choices'][0]
                if choice.get('finish_reason')!='stop':raise ValueError('truncated')
                raw=json.loads(choice['message']['content']);actual_topic=raw.pop('topic',None)
                if actual_topic not in TOPICS:raise ValueError('topic')
                raw['scores']=tuple(raw['scores']);validated=validate(raw,['source'])
            except (ValueError,KeyError,TypeError,IndexError):
                counts['rejected']+=1;errors.append('Ответ анализа не прошёл проверку схемы/темы. Публикация пропущена.');return
            normalize=lambda s:' '.join(s.split())
            if normalize(validated.summary) not in normalize(content):
                counts['rejected']+=1
                errors.append('Модель вернула неподтверждённый фрагмент; событие исключено.');return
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
                counts['saved']+=1;completed.add(entry.get('url',''));seen.add(url)
                j=d.get(Job,identifier);j.checkpoint=checkpoint(j.checkpoint);j.counts=dict(counts)
            with db.Sessions.begin() as d:dataset(d)
            progress('persisting')
        for entry in candidates():
            try:process(entry)
            except UncertainCall:
                counts['uncertain']=counts.get('uncertain',0)+1
            completed.add(entry.get('url',''))
            try:seen.add(normalized_url(entry.get('url','')))
            except ValueError:pass
            progress('persisting')
        stop_reason='target_reached' if counts['saved']>=30 else 'cancelled' if cancelled() else 'provider_error' if counts.get('uncertain',0) else 'sources_exhausted'
    except Exception as error:
        stop_reason='budget_exhausted' if isinstance(error,PilotDenied) and 'Жёсткий лимит' in str(error) else 'provider_error'
        errors.append(str(error) if isinstance(error,PilotDenied) else 'Сбор остановлен; проверенные результаты сохранены. Подробности скрыты.')
    finally:
        if started:
            with db.Sessions.begin() as d:
                budget=lock_budget(d);budget.sealed=True;j=d.get(Job,identifier)
                j.status=j.stage='cancelled' if j.cancellation_requested else 'partial';j.counts=counts;j.errors=errors
                j.result={'mode':'LIVE','topics_checked':counts['topics'],'stop_reason':stop_reason,'stop_message':{'target_reached':'Достигнут лимит 30 публикаций.','sources_exhausted':'Исчерпан план поиска по разрешённым источникам и дням периода; полнота интернета не гарантируется.','cancelled':'Сбор отменён или доступ отозван.','budget_exhausted':'Остатка бюджета $0.50 недостаточно для следующего запроса.','provider_error':'Сбор остановлен из-за ошибки провайдера; результаты сохранены.'}[stop_reason],'budget_usd':0.50,'spent_usd':max(0,budget.charged_micro-j.checkpoint.get('budget_start_micro',0))/1000000};j.payload={'date_from':start,'date_to':end};j.updated=time();j.lease_until=None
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
