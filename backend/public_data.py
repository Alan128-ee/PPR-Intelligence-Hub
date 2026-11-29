"""Общая проекция подтверждённых LIVE-результатов для всех разделов сайта."""
import hashlib
import json
from datetime import date
from sqlalchemy import select,text
from backend.models import Event,EventVersion,Setting,Source
from backend.fixtures import event_record
from uuid import uuid5,NAMESPACE_URL


def dataset(database):
    record=database.get(Setting,'live_pilot_news')
    if not record:return 'DEMO'
    if not record.value.get('items') and record.value.get('mode')!='LIVE':return 'DEMO'
    archive=database.get(Setting,'live_pilot_exports')
    signature=hashlib.sha256(json.dumps([record.value,archive.value if archive else {}],sort_keys=True,ensure_ascii=False).encode()).hexdigest()
    current=database.get(Setting,'public_live_projection')
    if current and current.value.get('hash')==signature:return 'LIVE'
    if database.bind.dialect.name=='postgresql':database.execute(text('SELECT pg_advisory_xact_lock(901906)'))
    for item in record.value['items']:
        if item.get('mode')!='LIVE':continue
        data={k:item.get(k,[] if k in ('evidence','products') else {} if k=='analysis' else False if k=='important' else None)
              for k in ('evidence','products','analysis','important','calendar','comparison')}
        # Ни конфигурация провайдера, ни журнал вызовов не попадают в публичную проекцию.
        digest=hashlib.sha256(json.dumps(item,sort_keys=True,ensure_ascii=False).encode()).hexdigest()
        row=database.get(Event,item['id'])
        if row and row.dataset!='LIVE':raise ValueError('Конфликт идентификатора набора данных.')
        if row and row.content_hash==digest:continue
        version=row.version+1 if row else item.get('version',1)
        row=database.merge(Event(id=item['id'],dataset='LIVE',event_key=item['id'],topic=item['topic'],
            publication_date=date.fromisoformat(item['publication_date']),title=item['title'],summary=item['summary'],
            score=round(item['score']),status=item['status'],version=version,content_hash=digest,data=data))
        database.flush()
        database.merge(EventVersion(event_id=row.id,version=version,snapshot=event_record(row)))
        for evidence in data['evidence']:
            sid=str(uuid5(NAMESPACE_URL,'LIVE:'+evidence['url']))
            if not database.get(Source,sid):database.add(Source(id=sid,dataset='LIVE',name=evidence['name'],
                section_url=evidence['url'],topic=item['topic'],kind='html',trust=0,enabled=False,status='verified',
                access_policy='Использован в проверенной публикации; постоянный мониторинг не включён.',frequency='manual'))
    # Старые файлы переносим в общий архив только после точного восстановления хэша снимка.
    if archive:
        from backend.models_digest import Digest
        from backend.exports import template_for
        from backend.config import TOPICS
        from time import time
        for item in archive.value.get('items',[]):
            parts=item.get('period','').split(' — ')
            if len(parts)!=2:continue
            begin,end=parts
            snapshot={'mode':'LIVE','date_from':begin,'date_to':end,'topics':list(TOPICS),
                'events':[v for v in record.value['items'] if v['status']=='published' and begin<=v['publication_date']<=end],
                'important':[],'detail':'standard','coverage':record.value.get('coverage',''),
                'template':template_for(database),'render_version':4,'public_origin':''}
            checksum=hashlib.sha256(json.dumps(snapshot,sort_keys=True,ensure_ascii=False).encode()).hexdigest()
            if checksum!=item.get('snapshot_hash'):continue
            identifier=str(uuid5(NAMESPACE_URL,'live-archive:'+checksum))
            if not database.get(Digest,identifier):database.add(Digest(id=identifier,dataset='LIVE',signature=checksum,
                snapshot_hash=checksum,date_from=date.fromisoformat(begin),date_to=date.fromisoformat(end),version=1,created=time(),
                snapshot=snapshot,assets={k:item[k] for k in ('html','pptx')}))
    identifiers=[v['id'] for v in record.value['items'] if v.get('mode')=='LIVE']
    for identifier in (current.value.get('ids',[]) if current else []):
        if identifier not in identifiers:
            old=database.get(Event,identifier)
            if old and old.dataset=='LIVE':old.status='archived'
    database.merge(Setting(key='public_live_projection',value={'hash':signature,'ids':identifiers}))
    database.flush()
    database.info['public_projection_pending']=True
    return 'LIVE'
