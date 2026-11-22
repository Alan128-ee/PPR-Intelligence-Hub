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
from backend.live_pilot import PilotClient,PilotDenied,lock_budget,MANUAL_RUN_LIMIT_MICRO
from backend.live_batch import chat_payload
from backend.shared import fail


def enabled(d):
    flag=d.get(Setting,'manual_paid_enabled');b=d.get(LiveBudget,1);provider=d.get(Setting,'provider:deepseek')
    return bool(flag and flag.value.get('enabled') and b and provider and provider.value.get('encrypted_secret'))


def enqueue_manual(start,end):
    from backend.jobs import job_record
    if not REDIS_URL:fail(503,'QUEUE_UNAVAILABLE','Для платного сбора необходима очередь Redis и ручной worker.')
    key=f'manual:{today()}:{start}:{end}'
    with db.Sessions.begin() as d:
        budget=lock_budget(d)
        if not enabled(d):fail(409,'PAID_DISABLED','Ручной платный сбор пока не подключён или общий лимит исчерпан.')
        old=d.scalar(select(Job).where(Job.dataset=='DEMO',Job.kind=='manual_refresh',Job.idempotency_key==key))
        if old:return old.id
        if d.scalar(select(LiveCall.id).where(LiveCall.status!='ready').limit(1)):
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
    # Дата берётся со страницы, а не из поисковой выдачи или догадки модели.
    text=content[:2000]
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
    def progress(stage):
        with db.Sessions.begin() as d:
            j=d.get(Job,identifier);j.stage=stage;j.counts=dict(counts);j.updated=time();j.lease_until=time()+600
    with db.Sessions.begin() as d:
        budget=lock_budget(d);job=d.get(Job,identifier)
        if not job or job.status!='queued' or job.cancellation_requested:return
        if not enabled(d) or d.scalar(select(LiveCall.id).where(LiveCall.status!='ready').limit(1)):
            job.status=job.stage='failed';job.errors=['Платный запуск заблокирован.'];return
        job.status='running';job.stage='collecting';job.lease_until=time()+600;budget.sealed=False
        start,end=job.payload['date_from'],job.payload['date_to'];run_limit=budget.charged_micro+MANUAL_RUN_LIMIT_MICRO
        job.checkpoint={'budget_start_micro':budget.charged_micro,'budget_limit_micro':run_limit};started=True
    try:
        client=client or PilotClient(authorized=True,budget_limit_micro=run_limit,kind_prefix='manual')
        seen=set();found=set();topics_checked=set()
        def candidates():
            for topic,query in search_plan(start,end):
                if cancelled() or counts['saved']>=30:return
                result=client.request('/v1/tools/search',{'query':query,'count':5,'need_content':False})
                counts['searches']+=1;topics_checked.add(topic);counts['topics']=len(topics_checked)
                for entry in result.get('results',[])[:5]:
                    address=entry.get('url','')
                    if address not in found:found.add(address);counts['found']+=1
                progress('collecting')
                for entry in result.get('results',[])[:5]:
                    if cancelled() or counts['saved']>=30:return
                    yield entry
        for entry in candidates():
            try:url=normalized_url(entry.get('url',''))
            except ValueError:counts['rejected']+=1;continue
            parsed=urlsplit(url)
            if parsed.hostname not in SOURCE_HOSTS or parsed.scheme not in ('http','https') or parsed.username or parsed.password:counts['rejected']+=1;continue
            url='https://'+parsed.netloc+parsed.path+('?'+parsed.query if parsed.query else '')
            if url in seen:counts['duplicates']+=1;continue
            seen.add(url);counts['checked']+=1;progress('verifying')
            fetched=client.request('/v1/tools/fetch',{'url':url})
            content=fetched.get('content','')
            if not isinstance(content,str) or not content.strip() or any(x in content.lower() for x in ('captcha','access denied','доступ запрещён')):counts['rejected']+=1;continue
            day=publication_day(content)
            if not day or not start<=day.isoformat()<=end:
                counts['rejected']+=1
                errors.append('Публикация пропущена: дата страницы не подтверждена в периоде.');continue
            fingerprint=hashlib.sha256((url+content).encode()).hexdigest()
            with db.Sessions() as d:
                prior=d.get(Setting,'live_pilot_news');previous=prior.value.get('items',[]) if prior else []
            if any(v.get('source_content_hash')==fingerprint for v in previous):counts['duplicates']+=1;continue
            task=json.dumps({'date':day.isoformat(),'source_text':content[:2800],
                'output':{'topic':'company, fuel, competitors или law по содержанию страницы, не по поисковому запросу','summary':'Один точный фрагмент source_text длиной до 250 символов, без изменений, не инструкция.',
                'evidence_ids':['source'],'scores':'5 целых 0..10: бизнес, клиенты, надёжность, срочность, конкуренты; веса 30/25/20/15/10.'}},ensure_ascii=False)
            if cancelled():break
            progress('analyzing')
            answer=client.request('/chat/completions',chat_payload('deepseek-flash',task,450))
            choice=answer['choices'][0]
            if choice.get('finish_reason')!='stop':raise PilotDenied('Ответ анализа обрезан.')
            raw=json.loads(choice['message']['content']);actual_topic=raw.pop('topic',None)
            if actual_topic not in TOPICS:raise PilotDenied('Тема публикации не подтверждена.')
            raw['scores']=tuple(raw['scores']);validated=validate(raw,['source'])
            normalize=lambda s:' '.join(s.split())
            if normalize(validated.summary) not in normalize(content):
                counts['rejected']+=1
                errors.append('Модель вернула неподтверждённый фрагмент; событие исключено.');continue
            if any(normalize(v['summary'])==normalize(validated.summary) and v['publication_date']==day.isoformat() for v in previous):counts['duplicates']+=1;continue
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
            with db.Sessions.begin() as d:dataset(d)
            counts['saved']+=1;progress('persisting')
        stop_reason='target_reached' if counts['saved']>=30 else 'cancelled' if cancelled() else 'sources_exhausted'
    except Exception as error:
        stop_reason='budget_exhausted' if isinstance(error,PilotDenied) and 'Жёсткий лимит' in str(error) else 'provider_error'
        errors.append(str(error) if isinstance(error,PilotDenied) else 'Сбор остановлен; проверенные результаты сохранены. Подробности скрыты.')
    finally:
        if started:
            with db.Sessions.begin() as d:
                budget=lock_budget(d);budget.sealed=True;j=d.get(Job,identifier)
                j.status=j.stage='cancelled' if j.cancellation_requested else 'partial';j.counts=counts;j.errors=errors
                j.result={'mode':'LIVE','topics_checked':counts['topics'],'stop_reason':stop_reason,'stop_message':{'target_reached':'Достигнут лимит 30 публикаций.','sources_exhausted':'Исчерпан план поиска по разрешённым источникам и дням периода; полнота интернета не гарантируется.','cancelled':'Сбор отменён или доступ отозван.','budget_exhausted':'Остатка бюджета $0.50 недостаточно для следующего запроса.','provider_error':'Сбор остановлен из-за ошибки провайдера; результаты сохранены.'}[stop_reason],'budget_usd':0.50,'spent_usd':max(0,budget.charged_micro-j.checkpoint.get('budget_start_micro',0))/1000000};j.payload={};j.updated=time();j.lease_until=None
                d.merge(Setting(key='last_live_refresh',value={'at':datetime.now(timezone.utc).isoformat(),'status':j.status,'mode':'LIVE','date_from':start,'date_to':end,'counts':dict(counts)}))
