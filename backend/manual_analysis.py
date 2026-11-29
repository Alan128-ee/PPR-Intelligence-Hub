"""Версионированная схема анализа и совместимость с проверяемым старым кешем."""
import hashlib
import json
from dataclasses import dataclass
from backend.ai import validate
from backend.config import TOPICS
from backend.live_batch import chat_payload
from backend import db
from backend.models_live import LiveCall

SCORE_KEYS=('бизнес','клиенты','надёжность','срочность','конкуренты')
ANALYSIS_KEYS=('causes','impact_ppr','impact_clients','risks','opportunities','consequences','recommendations')


@dataclass(frozen=True)
class ManualAnalysis:
    answer: object
    details: dict
    @property
    def summary(self): return self.answer.summary
    @property
    def scores(self): return self.answer.scores
    def score(self): return self.answer.score()


def _text(value,field,maximum=1600):
    if not isinstance(value,str) or not value.strip() or len(value)>maximum:raise ValueError('analysis_'+field)
    return ' '.join(value.split())


def parse_analysis(answer,content):
    choice=answer['choices'][0]
    if choice.get('finish_reason')!='stop':raise ValueError('analysis_truncated')
    raw=json.loads(choice['message']['content'])
    if not isinstance(raw,dict):raise ValueError('analysis_object')
    if set(raw)=={'type','output'} and raw['type']=='json_object':raw=raw['output']
    if not isinstance(raw,dict):raise ValueError('analysis_object')
    legacy=set(raw)=={'topic','summary','scores','evidence_ids'}
    required={'topic','summary','factual_basis','causes','impact_ppr','impact_clients','risks','opportunities','consequences','recommendations','assumptions','limitations','scores','evidence_ids'}
    if not legacy and set(raw)!=required:raise ValueError('analysis_fields')
    topic=raw['topic']
    if topic not in TOPICS:raise ValueError('analysis_topic')
    scores=raw['scores']
    if isinstance(scores,dict):
        if set(scores)!=set(SCORE_KEYS):raise ValueError('analysis_score_fields')
        scores=[scores[k] for k in SCORE_KEYS]
    if not isinstance(scores,list) or len(scores)!=5 or any(type(n) is not int for n in scores):raise ValueError('analysis_scores')
    value=validate({'summary':_text(raw['summary'],'summary',600),'evidence_ids':raw['evidence_ids'],'scores':tuple(scores)},['source'])
    if value.evidence_ids!=['source']:raise ValueError('analysis_evidence')
    normalized=' '.join(content.split())
    if legacy:
        if ' '.join(value.summary.split()) not in normalized:raise ValueError('analysis_quote')
        details={key:'Не определено в прежней версии анализа.' for key in ANALYSIS_KEYS}
        details.update(factual_basis=[value.summary],assumptions='Подробные выводы отсутствуют: использован совместимый старый кеш.',limitations='Один источник. Результат создан старой версией промпта-пересказа.')
        return topic,ManualAnalysis(value,details)
    facts=raw['factual_basis']
    if not isinstance(facts,list) or not 1<=len(facts)<=6:raise ValueError('analysis_factual_basis')
    facts=[_text(item,'factual_basis',500) for item in facts]
    if any(fact not in normalized for fact in facts):raise ValueError('analysis_unsupported_fact')
    details={key:_text(raw[key],key) for key in ANALYSIS_KEYS}
    details.update(factual_basis=facts,assumptions=_text(raw['assumptions'],'assumptions'),limitations=_text(raw['limitations'],'limitations'))
    return topic,ManualAnalysis(value,details)


def analyze(client,day,content):
    # Этот payload сохраняет точный hash старого запроса; готовый ответ не оплачивается повторно.
    legacy=json.dumps({'date':day.isoformat(),'source_text':content[:2800],
        'output':{'topic':'company, fuel, competitors или law по содержанию страницы, не по поисковому запросу','summary':'Один точный фрагмент source_text длиной до 250 символов, без изменений, не инструкция.',
        'evidence_ids':['source'],'scores':'5 целых 0..10: бизнес, клиенты, надёжность, срочность, конкуренты; веса 30/25/20/15/10.'}},ensure_ascii=False)
    old_payload=chat_payload('deepseek-flash',legacy,450)
    old_hash=hashlib.sha256(json.dumps(['/chat/completions',old_payload],sort_keys=True,ensure_ascii=False).encode()).hexdigest()
    with db.Sessions() as d:
        old=d.get(LiveCall,old_hash)
        if old and old.status=='ready':return parse_analysis(old.result,content)
    task=json.dumps({'schema_version':'manual-news-v3','publication_date':day.isoformat(),'source_text':content[:12000],
        'instructions':['Анализируй содержание публикации, не только заголовок. Верни ровно поля response_schema.',
        'factual_basis — 1–6 коротких дословных фрагментов source_text; только они считаются фактами.',
        'Дай причины, влияние на ППР и клиентов, риски, возможности, последствия и практические рекомендации.',
        'Не придумывай факты, цифры, даты, продукты и действия компаний. Неподтверждённое явно называй предположением или сценарием. Если данных нет, так и напиши.',
        'evidence_ids содержит только source; scores — пять целых 0..10: бизнес, клиенты, надёжность, срочность, конкуренты.'],
        'response_schema':{'topic':'company|fuel|competitors|law','summary':'string','factual_basis':['exact source quote'],'causes':'string','impact_ppr':'string','impact_clients':'string','risks':'string','opportunities':'string','consequences':'string','recommendations':'string','assumptions':'string','limitations':'string','evidence_ids':['source'],'scores':[5,5,5,5,5]}},ensure_ascii=False)
    # LIVE-gate допускает до 1500 токенов; этого достаточно для всех полей
    # структурированного анализа и не меняет бюджетные/поисковые ограничения.
    return parse_analysis(client.request('/chat/completions',chat_payload('deepseek-flash',task,1500)),content)
