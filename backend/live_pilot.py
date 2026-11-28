"""Разовый LIVE оператора: отдельный от DEMO транспорт, без HTTP-маршрута запуска."""
import argparse
import hashlib
import ipaddress
import json
import math
import re
import socket
import sys
from time import monotonic, time, sleep

import httpx
from sqlalchemy import select, text
from backend import db
from backend.admin_api import cipher
from backend.models import Setting
from backend.models_live import LiveBudget, LiveCall

LIMIT_MICRO = 50_000
MANUAL_RUN_LIMIT_MICRO = 500_000
WEB_TOOL_RESERVE_MICRO = 50_000
PRICING_DATE = '2026-11-20'
MODELS = {'deepseek-flash': (0.3, 1.2), 'deepseek-v4-pro': (1.32, 3.96)}
SOURCE_HOSTS = {'www.cbr.ru', 'cbr.ru', 'kartline.ru', 'rosstat.gov.ru', 'www.petrolplus.ru', 'petrolplus.ru', 'cardex.ru', 'masters.ru'}


class PilotDenied(ValueError): pass
class UncertainCall(PilotDenied):
    def __init__(self,message,*,cached=False):
        super().__init__(message);self.cached=cached
class SafeRetry(PilotDenied): pass


def diagnostics(error,path,status,attempt):
    detail=''
    if isinstance(error,PilotDenied):
        detail=re.sub(r'(?i)(bearer\s+|api[_-]?key[=:]\s*)\S+',r'\1[скрыто]',str(error))
        detail=re.sub(r'(?i)sk-[A-Za-z0-9_-]{12,}','[скрыто]',detail)[:240]
    return {'endpoint':path,'http_status':status,'exception_type':type(error).__name__,'detail':detail,
        'category':'http_error' if status and status!=200 else 'timeout' if isinstance(error,httpx.TimeoutException) else 'invalid_response' if isinstance(error,(ValueError,KeyError,TypeError)) else 'transport_error',
        'attempt':attempt,'retry_safe':isinstance(error,(httpx.ConnectError,httpx.ConnectTimeout,httpx.PoolTimeout))}



class PinnedTransport(httpx.BaseTransport):
    """DNS проверяется один раз; соединение с выбранным публичным IP, TLS SNI исходного хоста."""
    def __init__(self): self.inner = httpx.HTTPTransport(retries=0)
    def handle_request(self, request):
        host = request.url.host
        if request.url.scheme != 'https' or host != 'api.deepseek.com' or request.url.port not in (None, 443):
            raise PilotDenied('Недопустимый адрес провайдера.')
        addresses = [item[4][0] for item in socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)]
        if not addresses or any(not ipaddress.ip_address(ip).is_global for ip in addresses):
            raise PilotDenied('Непубличный DNS адрес провайдера.')
        pinned = httpx.Request(request.method, request.url.copy_with(host=addresses[0]),
            headers={**dict(request.headers), 'host': host}, content=request.read(),
            extensions={**request.extensions, 'sni_hostname': host})
        return self.inner.handle_request(pinned)
    def close(self): self.inner.close()


def lock_budget(database):
    if database.bind.dialect.name == 'postgresql':
        database.execute(text('SELECT pg_advisory_xact_lock(901905)'))
    else:
        database.execute(text('BEGIN IMMEDIATE'))
    return database.get(LiveBudget, 1)


def credential():
    with db.Sessions() as database:
        record = database.get(Setting, 'provider:deepseek')
        if not record or record.value.get('endpoint') != 'https://api.deepseek.com' or not record.value.get('encrypted_secret'):
            raise PilotDenied('DeepSeek не подключён.')
        try: return cipher().decrypt(record.value['encrypted_secret'].encode()).decode()
        except Exception: raise PilotDenied('Не удалось открыть серверный ключ.') from None


def reservation(path, payload):
    raw = json.dumps(payload,ensure_ascii=False,sort_keys=True).encode()
    if len(raw) > 16_000: raise PilotDenied('Вход превышает лимит пилота.')
    if path in ('/v1/tools/search','/v1/tools/fetch'): return 750
    if path != '/chat/completions' or payload.get('model') not in MODELS:
        raise PilotDenied('Метод не разрешён.')
    web_tools=payload.get('tools')
    allowed={'model','messages','max_tokens','thinking','response_format','stream','temperature'}
    if web_tools is not None:allowed|={'tools','tool_choice','safety_check'}
    if set(payload) - allowed:
        raise PilotDenied('Веб-инструменты и дополнительные параметры запрещены.')
    messages=payload.get('messages')
    if (not isinstance(messages,list) or not 1<=len(messages)<=4 or
        any(not isinstance(m,dict) or set(m)!={'role','content'} or m['role'] not in ('system','user')
            or not isinstance(m['content'],str) for m in messages) or
        (payload.get('response_format')!={'type':'json_object'} if web_tools is None else payload.get('response_format') not in (None,{'type':'text'}))):
        raise PilotDenied('Только ограниченные текстовые JSON-запросы без файлов и изображений.')
    if web_tools is not None:
        if (not isinstance(web_tools,list) or not 1<=len(web_tools)<=2 or
            any(not isinstance(tool,dict) or set(tool)!={'type'} or tool['type'] not in ('deepseek_web_search','deepseek_read_url') for tool in web_tools) or
            len({tool['type'] for tool in web_tools})!=len(web_tools) or payload.get('tool_choice','auto') not in ('auto','required') or
            payload.get('safety_check') not in (None,{'level':'high'})):
            raise PilotDenied('Неверная конфигурация веб-инструментов DeepSeek.')
    if 'temperature' in payload and (type(payload['temperature']) not in (int,float) or not 0<=payload['temperature']<=2):
        raise PilotDenied('Неверная температура.')
    maximum = payload.get('max_tokens')
    if type(maximum) is not int or not 1 <= maximum <= 1500 or payload.get('thinking') != {'type':'disabled'} or payload.get('stream') is not False:
        raise PilotDenied('Нужен ограниченный ответ без thinking/stream.')
    inp, out = MODELS[payload['model']]
    # Серверный веб-поиск добавляет контекст, которого нет в исходном JSON.
    # Резерв $0.05 покрывает полный контекст модели и остаётся внутри лимита
    # $0.50 на ручной запуск; после ответа списывается только проверяемый usage.
    estimate=math.ceil((len(raw)+2048)*inp + maximum*out)
    return max(estimate,WEB_TOOL_RESERVE_MICRO) if web_tools is not None else estimate


def validate_target(path,payload,source_hosts=None):
    if path == '/v1/tools/search':
        if set(payload) != {'query','count','need_content'} or not 1 <= len(payload['query']) <=128 or payload['count']>5 or payload['need_content'] is not False:
            raise PilotDenied('Недопустимый поисковый запрос.')
    if path == '/v1/tools/fetch':
        from urllib.parse import urlsplit
        p=urlsplit(payload.get('url',''))
        if set(payload) != {'url'} or p.scheme!='https' or p.hostname not in (source_hosts or SOURCE_HOSTS) or p.username or p.password or p.port not in (None,443) or p.fragment:
            raise PilotDenied('Источник не разрешён для пилота.')


class PilotClient:
    def __init__(self, authorized=False, transport=None, budget_limit_micro=None, kind_prefix='',job_id=None,
            run_limit_micro=None):
        if not authorized: raise PilotDenied('Только явный операторский запуск этапа 09.')
        self.transport=transport
        self.budget_limit_micro=budget_limit_micro
        self.kind_prefix=kind_prefix
        self.job_id=job_id
        self.run_limit_micro=run_limit_micro
        if (job_id is None)!=(run_limit_micro is None):
            raise PilotDenied('Для параллельного запуска нужны ID задачи и её лимит.')
        self.source_hosts=set(SOURCE_HOSTS)
    def allow_source_host(self,host):
        if not isinstance(host,str) or len(host)>253 or not re.fullmatch(r'[A-Za-z0-9.-]+',host) or '..' in host:
            raise PilotDenied('Недопустимый домен источника.')
        addresses={item[4][0] for item in socket.getaddrinfo(host,443,type=socket.SOCK_STREAM)}
        if not addresses or any(not ipaddress.ip_address(value).is_global for value in addresses):
            raise PilotDenied('Непубличный DNS адрес источника.')
        self.source_hosts.add(host.lower())
    def request(self,path,payload,*,acceptance_slot=None):
        for attempt in range(3):
            try:return self._request_once(path,payload,acceptance_slot=acceptance_slot)
            except SafeRetry:
                if attempt==2:raise PilotDenied('PROVIDER_CONNECT_FAILED: три безопасные попытки соединения исчерпаны.') from None
                sleep(0.2*(attempt+1))

    def _request_once(self,path,payload,*,acceptance_slot=None):
        validate_target(path,payload,self.source_hosts)
        reserve=reservation(path,payload)
        request_hash=hashlib.sha256(json.dumps([path,payload],sort_keys=True,ensure_ascii=False).encode()).hexdigest()
        # Ручные задачи независимы: одинаковый запрос в двух одновременных
        # запусках не должен превращать второй запуск в PAID_UNCERTAIN.
        # Внутри одной задачи прежняя идемпотентность и защита от повторной
        # оплаты сохраняются.
        identifier=(hashlib.sha256((self.job_id+':'+request_hash).encode()).hexdigest()
            if self.job_id is not None else request_hash)
        if acceptance_slot is not None:
            if type(acceptance_slot) is not int or acceptance_slot not in (1,2,3):
                raise PilotDenied('Разрешены только три приёмочных прогона.')
            with db.Sessions() as database:
                campaigns=[database.get(Setting,k) for k in ('live_acceptance_campaign','live_acceptance_campaign_v4')]
                campaign=next((c for c in campaigns if c and c.value.get('request_hash')==request_hash),None)
                if not campaign:
                    raise PilotDenied('Приёмочный запрос не соответствует зафиксированному протоколу.')
                identifier=hashlib.sha256((campaign.value['id']+':'+str(acceptance_slot)+':'+request_hash).encode()).hexdigest()
        key=credential() # Никаких ключей из environment и браузера.
        if key in json.dumps(payload): raise PilotDenied('Ключ не должен попадать в текст запроса.')
        with db.Sessions.begin() as database:
            budget=lock_budget(database)
            previous=database.get(LiveCall,identifier)
            if previous:
                if previous.status=='ready': return previous.result
                if previous.status!='failed':raise UncertainCall('PAID_UNCERTAIN: запрос с неизвестным исходом не повторяется; резерв сохранён.',cached=True)
                prior=database.get(Setting,'live_diagnostic:'+identifier)
                if prior and prior.value.get('attempt',0)>=3:raise PilotDenied('PROVIDER_CONNECT_FAILED: лимит безопасных повторов исчерпан.')
            if budget.sealed and self.budget_limit_micro is None and self.job_id is None: raise PilotDenied('Пилот закрыт; операторские расходы запрещены. Для обычного LIVE нужен подтверждённый ручной запуск.')
            if self.job_id is not None:
                from backend.models_jobs import Job
                job=database.get(Job,self.job_id)
                if not job or not job.paid or job.kind!='manual_refresh':raise PilotDenied('Платная задача не найдена.')
                checkpoint=dict(job.checkpoint or {})
                spent=checkpoint.get('spent_micro',0)
                if type(spent) is not int or spent<0:raise PilotDenied('Повреждён учёт бюджета задачи.')
                if spent+reserve>self.run_limit_micro:raise PilotDenied('Жёсткий лимит $0.50 на один запуск.')
                checkpoint['spent_micro']=spent+reserve;job.checkpoint=checkpoint
            else:
                limit=self.budget_limit_micro if self.budget_limit_micro is not None else LIMIT_MICRO
                if budget.charged_micro+reserve > limit:
                    raise PilotDenied('Жёсткий лимит $0.50 на один запуск.' if self.budget_limit_micro is not None else 'Жёсткий лимит $0.05.')
            budget.charged_micro+=reserve
            kind=payload.get('model',path.rsplit('/',1)[-1])
            prior=database.get(Setting,'live_diagnostic:'+identifier)
            attempt=(prior.value.get('attempt',0) if prior else 0)+1
            database.merge(LiveCall(id=identifier,kind=((self.kind_prefix+':') if self.kind_prefix else '')+kind,status='reserved',
                reserved_micro=reserve,charged_micro=reserve,created=time(),result={},usage={}))
        started=monotonic();http_status=None
        try:
            with httpx.Client(transport=self.transport or PinnedTransport(),trust_env=False,follow_redirects=False,timeout=45) as client:
                with client.stream('POST','https://api.deepseek.com'+path,headers={'Authorization':'Bearer '+key},json=payload) as response:
                    http_status=response.status_code
                    if response.status_code!=200: raise PilotDenied('Ответ провайдера HTTP '+str(response.status_code))
                    chunks=[]; size=0
                    for chunk in response.iter_bytes():
                        size+=len(chunk)
                        if size>2_000_000: raise PilotDenied('Ответ превышает лимит.')
                        chunks.append(chunk)
                    raw=b''.join(chunks)
            if key.encode() in raw: raise PilotDenied('Ответ содержит секрет; содержимое не сохраняется.')
            result=json.loads(raw)
            if key in json.dumps(result,ensure_ascii=False): raise PilotDenied('Ответ содержит секрет.')
            usage=result.get('usage',{})
            charge=reserve
            if path=='/chat/completions':
                inp,out=MODELS[payload['model']]
                prompt=usage.get('prompt_tokens',usage.get('input_tokens'))
                completion=usage.get('completion_tokens',usage.get('output_tokens'))
                if type(prompt) is not int or type(completion) is not int or prompt<0 or completion<0:
                    raise PilotDenied('Нет проверяемого usage; резерв сохранён.')
                charge=math.ceil(prompt*inp+completion*out)
                if charge>reserve:
                    raise PilotDenied('Usage превышает резерв; дальнейшие запросы запрещены. '
                        f'prompt_tokens={prompt}; completion_tokens={completion}; '
                        f'reserve_micro={reserve}; observed_micro={charge}.')
            with db.Sessions.begin() as database:
                budget=lock_budget(database); call=database.get(LiveCall,identifier)
                budget.charged_micro-=reserve-charge
                call.charged_micro=charge;call.usage=usage;call.result=result;call.status='ready';call.elapsed_ms=int((monotonic()-started)*1000)
                if self.job_id is not None:
                    from backend.models_jobs import Job
                    job=database.get(Job,self.job_id);checkpoint=dict(job.checkpoint or {})
                    checkpoint['spent_micro']=max(0,checkpoint.get('spent_micro',reserve)-reserve+charge);job.checkpoint=checkpoint
            return result
        except Exception as error:
            detail=diagnostics(error,path,http_status,attempt)
            with db.Sessions.begin() as database:
                budget=lock_budget(database); call=database.get(LiveCall,identifier)
                if detail['retry_safe']:
                    budget.charged_micro-=reserve;call.charged_micro=0;call.status='failed'
                    if self.job_id is not None:
                        from backend.models_jobs import Job
                        job=database.get(Job,self.job_id);checkpoint=dict(job.checkpoint or {})
                        checkpoint['spent_micro']=max(0,checkpoint.get('spent_micro',reserve)-reserve);job.checkpoint=checkpoint
                else:call.status='uncertain';budget.sealed=True
                call.elapsed_ms=int((monotonic()-started)*1000)
                database.merge(Setting(key='live_diagnostic:'+identifier,value=detail))
            if detail['retry_safe']:raise SafeRetry('Соединение не установлено; запрос не отправлен.') from None
            raise UncertainCall('PROVIDER_ERROR: '+detail['category']+'; HTTP '+str(http_status)+'; '+detail['exception_type']+'. Резерв сохранён, этот запрос не повторяется.') from None


def report(database):
    b=database.get(LiveBudget,1)
    calls=database.scalars(select(LiveCall).order_by(LiveCall.created)).all()
    return {'mode':'LIVE_PILOT','budget_usd':0.05,'upper_cost_usd':b.charged_micro/1_000_000,
        'manual_run_budget_usd':MANUAL_RUN_LIMIT_MICRO/1000000,'sealed':b.sealed,'auto_refresh':False,'pricing_date':PRICING_DATE,
        'calls':[{'id':c.id,'kind':c.kind,'status':c.status,'upper_cost_usd':c.charged_micro/1_000_000,
                  'usage':c.usage,'elapsed_ms':c.elapsed_ms,'diagnostic':(database.get(Setting,'live_diagnostic:'+c.id).value if database.get(Setting,'live_diagnostic:'+c.id) else {'endpoint':'unknown','http_status':None,'exception_type':'NotRecorded','category':'legacy_unknown','attempt':1,'retry_safe':False} if c.status=='uncertain' else None)} for c in calls]}


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--authorize-stage09',action='store_true',required=True)
    parser.add_argument('--path',choices=['/chat/completions','/v1/tools/search','/v1/tools/fetch'])
    parser.add_argument('--seal',action='store_true')
    args=parser.parse_args()
    if args.seal:
        with db.Sessions.begin() as d: lock_budget(d).sealed=True
        print('Пилот закрыт.');return
    try:
        result=PilotClient(authorized=True).request(args.path,json.load(sys.stdin))
    except Exception as error:
        raise SystemExit(str(error) if isinstance(error,PilotDenied) else 'Ошибка пилота; подробности скрыты.') from None
    print(json.dumps(result,ensure_ascii=False))


if __name__=='__main__': main()
