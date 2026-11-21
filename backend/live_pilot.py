"""Разовый LIVE оператора: отдельный от DEMO транспорт, без HTTP-маршрута запуска."""
import argparse
import hashlib
import ipaddress
import json
import math
import socket
import sys
from time import monotonic, time

import httpx
from sqlalchemy import select, text
from backend import db
from backend.admin_api import cipher
from backend.models import Setting
from backend.models_live import LiveBudget, LiveCall

LIMIT_MICRO = 50_000
MANUAL_RUN_LIMIT_MICRO = 500_000
PRICING_DATE = '2026-11-20'
MODELS = {'deepseek-flash': (0.3, 1.2), 'deepseek-v4-pro': (1.32, 3.96)}
SOURCE_HOSTS = {'www.cbr.ru', 'cbr.ru', 'kartline.ru', 'rosstat.gov.ru', 'www.petrolplus.ru', 'petrolplus.ru', 'cardex.ru', 'masters.ru'}


class PilotDenied(ValueError): pass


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
    if set(payload) - {'model','messages','max_tokens','thinking','response_format','stream','temperature'}:
        raise PilotDenied('Веб-инструменты и дополнительные параметры запрещены.')
    messages=payload.get('messages')
    if (not isinstance(messages,list) or not 1<=len(messages)<=4 or
        any(not isinstance(m,dict) or set(m)!={'role','content'} or m['role'] not in ('system','user')
            or not isinstance(m['content'],str) for m in messages) or
        payload.get('response_format')!={'type':'json_object'}):
        raise PilotDenied('Только ограниченные текстовые JSON-запросы без файлов и изображений.')
    if 'temperature' in payload and (type(payload['temperature']) not in (int,float) or not 0<=payload['temperature']<=2):
        raise PilotDenied('Неверная температура.')
    maximum = payload.get('max_tokens')
    if type(maximum) is not int or not 1 <= maximum <= 1500 or payload.get('thinking') != {'type':'disabled'} or payload.get('stream') is not False:
        raise PilotDenied('Нужен ограниченный ответ без thinking/stream.')
    inp, out = MODELS[payload['model']]
    # Консервативная оценка: каждый байт JSON как входной токен + запас framing.
    return math.ceil((len(raw)+2048)*inp + maximum*out)


def validate_target(path,payload):
    if path == '/v1/tools/search':
        if set(payload) != {'query','count','need_content'} or not 1 <= len(payload['query']) <=128 or payload['count']>5 or payload['need_content'] is not False:
            raise PilotDenied('Недопустимый поисковый запрос.')
    if path == '/v1/tools/fetch':
        from urllib.parse import urlsplit
        p=urlsplit(payload.get('url',''))
        if set(payload) != {'url'} or p.scheme!='https' or p.hostname not in SOURCE_HOSTS or p.username or p.password or p.port not in (None,443) or p.fragment:
            raise PilotDenied('Источник не разрешён для пилота.')


class PilotClient:
    def __init__(self, authorized=False, transport=None, budget_limit_micro=None, kind_prefix=''):
        if not authorized: raise PilotDenied('Только явный операторский запуск этапа 09.')
        self.transport=transport
        self.budget_limit_micro=budget_limit_micro
        self.kind_prefix=kind_prefix
    def request(self,path,payload,*,acceptance_slot=None):
        validate_target(path,payload)
        reserve=reservation(path,payload)
        request_hash=hashlib.sha256(json.dumps([path,payload],sort_keys=True,ensure_ascii=False).encode()).hexdigest()
        identifier=request_hash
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
                raise PilotDenied('Этот запрос уже отправлялся; автоматический retry запрещён.')
            if budget.sealed: raise PilotDenied('Пилот закрыт; новые расходы запрещены.')
            if database.scalar(select(LiveCall.id).where(LiveCall.status=='reserved').limit(1)):
                raise PilotDenied('Одна платная задача уже активна или её исход неизвестен.')
            limit=self.budget_limit_micro if self.budget_limit_micro is not None else LIMIT_MICRO
            if budget.charged_micro+reserve > limit:
                raise PilotDenied('Жёсткий лимит $0.50 на один запуск.' if self.budget_limit_micro is not None else 'Жёсткий лимит $0.05.')
            budget.charged_micro+=reserve
            kind=payload.get('model',path.rsplit('/',1)[-1])
            database.add(LiveCall(id=identifier,kind=(self.kind_prefix+':'+kind)[:32],status='reserved',
                reserved_micro=reserve,charged_micro=reserve,created=time(),result={},usage={}))
        started=monotonic()
        try:
            with httpx.Client(transport=self.transport or PinnedTransport(),trust_env=False,follow_redirects=False,timeout=45) as client:
                with client.stream('POST','https://api.deepseek.com'+path,headers={'Authorization':'Bearer '+key},json=payload) as response:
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
                prompt,completion=usage.get('prompt_tokens'),usage.get('completion_tokens')
                if type(prompt) is not int or type(completion) is not int or prompt<0 or completion<0:
                    raise PilotDenied('Нет проверяемого usage; резерв сохранён.')
                charge=math.ceil(prompt*inp+completion*out)
                if charge>reserve: raise PilotDenied('Usage превышает резерв; дальнейшие запросы запрещены.')
            with db.Sessions.begin() as database:
                budget=lock_budget(database); call=database.get(LiveCall,identifier)
                budget.charged_micro-=reserve-charge
                call.charged_micro=charge;call.usage=usage;call.result=result;call.status='ready';call.elapsed_ms=int((monotonic()-started)*1000)
            return result
        except Exception:
            # При неопределённом исходе весь резерв остаётся израсходованным.
            with db.Sessions.begin() as database:
                budget=lock_budget(database); call=database.get(LiveCall,identifier)
                call.status='uncertain';budget.sealed=True
            raise PilotDenied('LIVE-запрос не завершён. Резерв сохранён, пилот закрыт; подробности и секреты скрыты.') from None


def report(database):
    b=database.get(LiveBudget,1)
    calls=database.scalars(select(LiveCall).order_by(LiveCall.created)).all()
    return {'mode':'LIVE_PILOT','budget_usd':0.05,'upper_cost_usd':b.charged_micro/1_000_000,
        'manual_run_budget_usd':MANUAL_RUN_LIMIT_MICRO/1000000,'sealed':b.sealed,'auto_refresh':False,'pricing_date':PRICING_DATE,
        'calls':[{'id':c.id,'kind':c.kind,'status':c.status,'upper_cost_usd':c.charged_micro/1_000_000,
                  'usage':c.usage,'elapsed_ms':c.elapsed_ms} for c in calls]}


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
