"""Версионированная схема анализа и совместимость с проверяемым старым кешем."""
import hashlib
import json
from backend.ai import validate
from backend.config import TOPICS
from backend.live_batch import chat_payload
from backend import db
from backend.models_live import LiveCall

SCORE_KEYS=('бизнес','клиенты','надёжность','срочность','конкуренты')


def parse_analysis(answer,content):
    choice=answer['choices'][0]
    if choice.get('finish_reason')!='stop':raise ValueError('analysis_truncated')
    raw=json.loads(choice['message']['content'])
    if not isinstance(raw,dict):raise ValueError('analysis_object')
    if set(raw)=={'type','output'} and raw['type']=='json_object':raw=raw['output']
    if not isinstance(raw,dict) or set(raw)!={'topic','summary','scores','evidence_ids'}:raise ValueError('analysis_fields')
    topic=raw['topic']
    if topic not in TOPICS:raise ValueError('analysis_topic')
    scores=raw['scores']
    if isinstance(scores,dict):
        if set(scores)!=set(SCORE_KEYS):raise ValueError('analysis_score_fields')
        scores=[scores[k] for k in SCORE_KEYS]
    if not isinstance(scores,list) or len(scores)!=5 or any(type(n) is not int for n in scores):raise ValueError('analysis_scores')
    value=validate({'summary':raw['summary'],'evidence_ids':raw['evidence_ids'],'scores':tuple(scores)},['source'])
    if value.evidence_ids!=['source']:raise ValueError('analysis_evidence')
    if ' '.join(value.summary.split()) not in ' '.join(content.split()):raise ValueError('analysis_quote')
    return topic,value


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
    task=json.dumps({'schema_version':'manual-news-v2','publication_date':day.isoformat(),'source_text':content[:2800],
        'instructions':'Верни один плоский объект ровно с четырьмя полями topic, summary, evidence_ids, scores. Не оборачивай его в output/type. Тема по содержанию: company, fuel, competitors или law. Summary — неизменный фрагмент source_text до 250 символов. Scores — массив пяти целых 0..10 в порядке: бизнес, клиенты, надёжность, срочность, конкуренты. Только source как evidence ID.',
        'response_example':{'topic':'law','summary':'точный фрагмент страницы','evidence_ids':['source'],'scores':[5,5,5,5,5]}},ensure_ascii=False)
    return parse_analysis(client.request('/chat/completions',chat_payload('deepseek-flash',task,450)),content)
