from backend.public_data import dataset
import io
import os
from datetime import date
from pathlib import Path
from time import time
from uuid import uuid4
from zipfile import ZipFile

from jinja2 import Environment, FileSystemLoader, select_autoescape
from pptx import Presentation
from pptx.dml.color import RGBColor
from pptx.enum.shapes import MSO_SHAPE_TYPE
from pptx.util import Inches, Pt
from sqlalchemy import func, select

from backend import db
from backend.collectors import digest_hash
from backend.config import MODE, PUBLIC_ORIGIN, ROOT, TOPICS
from backend.fixtures import event_record
from backend.jobs import tick
from backend.knowledge import validate_office
from backend.models import Event, Setting
from backend.models_digest import Digest
from backend.storage import blob_path, store_blob

env = Environment(loader=FileSystemLoader(ROOT / 'templates'), autoescape=select_autoescape(('html',)))
ORIGINAL_NAME = 'Шаблон Презентации.pptx'


def validate_template(data):
    validate_office(data, 'ppt/presentation.xml')
    with ZipFile(io.BytesIO(data)) as archive:
        from lxml import etree
        for name in archive.namelist():
            if not name.endswith('.rels'):
                continue
            tree = etree.fromstring(archive.read(name), parser=etree.XMLParser(resolve_entities=False, no_network=True))
            if any(node.get('TargetMode') == 'External' for node in tree):
                raise ValueError('Шаблон содержит внешние связи.')
    result = Presentation(io.BytesIO(data))
    if (round(result.slide_width / result.slide_height, 4) != round(16 / 9, 4) or len(result.slides) < 14
            or result.slide_layouts[0].placeholders or not all(
            any(shape.shape_type == MSO_SHAPE_TYPE.PICTURE and shape.left == 0 and shape.top == 0
                for shape in result.slides[index].shapes) for index in (0, 13))):
        raise ValueError('Нужен совместимый 16:9 шаблон: обложка №1, текстовый фон №14 и пустой макет №1.')
    return result


def template_for(database):
    active = database.get(Setting, 'active_template')
    if active:
        return active.value['hash']
    path = Path(os.getenv('PPR_TEMPLATE_PATH', ROOT / 'materials' / ORIGINAL_NAME))
    if not path.is_file():
        return 'temporary-v1'
    data = path.read_bytes()
    validate_template(data)
    return store_blob(data, 'templates', 'pptx')


def overall_analysis(events):
    """Сводка из сохранённых анализов: без нового ИИ-вызова и новых фактов."""
    if not events:
        return {'trends':'Подтверждённых событий за период нет.','relationships':'Взаимосвязи не определены.','strategic_conclusions':'Стратегические выводы невозможны без данных.','recommendations':'Продолжить проверку источников.'}
    topics=[]
    for event in events:
        if event['topic'] not in topics:topics.append(event['topic'])
    parts=[]
    for topic in topics:
        selected=[event for event in events if event['topic']==topic]
        signals=[event.get('analysis',{}).get('consequences') for event in selected]
        signals=[value for value in signals if value and not value.startswith('Не определено')]
        parts.append(f'{TOPICS[topic]}: {len(selected)} событий'+(f'; {signals[0]}' if signals else '.'))
    recs=[]
    for event in events:
        value=event.get('analysis',{}).get('recommendations')
        if value and value not in recs and not value.startswith('Не определено'):recs.append(value)
    return {'trends':' '.join(parts),'relationships':('События затрагивают направления: '+', '.join(TOPICS[t] for t in topics)+'. Причинная связь источниками не подтверждена.' if len(topics)>1 else 'Подтверждённой причинной связи между событиями не установлено.'),'strategic_conclusions':'Приоритет наблюдения определяется сохранёнными оценками влияния; выводы являются аналитической интерпретацией, а не подтверждёнными фактами.','recommendations':' '.join(recs[:5]) or 'Сверить события с владельцами затронутых продуктов и продолжить мониторинг.'}


def snapshot_for(database, payload):
    start, end = map(date.fromisoformat, (payload['date_from'], payload['date_to']))
    config = {key: payload[key] for key in ('date_from', 'date_to', 'topics', 'max_events', 'detail')}
    signature = digest_hash(config)
    ranked = database.scalars(select(Event).where(Event.dataset == dataset(database), Event.status == 'published',
        Event.topic.in_(config['topics']), Event.publication_date.between(start, end)).order_by(Event.score.desc(),
        Event.publication_date.desc(), Event.id).limit(config['max_events'])).all()
    events = [event_record(event) for event in ranked]
    snapshot = {**config, 'mode': dataset(database), 'events': events, 'template': template_for(database), 'coverage': 'Сохранённые LIVE-публикации, покрытие ограничено.' if dataset(database)=='LIVE' else 'Учебный набор, покрытие ограничено.', 'overall_analysis':overall_analysis(events),
                'important': [item['id'] for item in events if item['important']][:5], 'schema_version': 1,
                'public_origin': PUBLIC_ORIGIN, 'render_version': 2}
    checksum = digest_hash(snapshot)
    existing = database.scalar(select(Digest).where(Digest.dataset == dataset(database), Digest.snapshot_hash == checksum))
    if existing:
        return existing
    last = database.scalar(select(func.max(Digest.version)).where(Digest.dataset == dataset(database), Digest.signature == signature)) or 0
    record = Digest(id=str(uuid4()), dataset=dataset(database), signature=signature, snapshot_hash=checksum,
                    date_from=start, date_to=end, version=last + 1, created=time(), snapshot=snapshot)
    database.add(record)
    database.flush()
    return record


def render_html(snapshot, version, checksum):
    snapshot={**snapshot,'overall_analysis':snapshot.get('overall_analysis',overall_analysis(snapshot.get('events',[])))}
    return env.get_template('digest.html').render(snapshot=snapshot, version=version, checksum=checksum, topics=TOPICS,
                                                public_origin='' if snapshot.get('mode')=='LIVE' else snapshot.get('public_origin', PUBLIC_ORIGIN)).encode()


def fill_text(slide, text, left, top, width, height, size, bold=False, link=None):
    box = slide.shapes.add_textbox(Inches(left), Inches(top), Inches(width), Inches(height))
    box.text_frame.word_wrap = True
    para = box.text_frame.paragraphs[0]
    run = para.add_run()
    run.text = text
    run.font.name, run.font.size, run.font.bold = 'Onest', Pt(size), bold
    run.font.color.rgb = RGBColor.from_string('0165C0' if link else '000000')
    if link:
        run.hyperlink.address = link
    return box


def render_pptx(snapshot, version, checksum):
    public_origin = '' if snapshot.get('mode')=='LIVE' else snapshot.get('public_origin', PUBLIC_ORIGIN)
    backgrounds = (None, None)
    if snapshot['template'] == 'temporary-v1':
        deck = Presentation()
        deck.slide_width, deck.slide_height = Inches(13.33333), Inches(7.5)
        layout = deck.slide_layouts[6]
    else:
        data = blob_path(snapshot['template'], 'templates', 'pptx').read_bytes()
        deck = validate_template(data)
        backgrounds = tuple(next(shape.image.blob for shape in deck.slides[index].shapes
                                 if shape.shape_type == MSO_SHAPE_TYPE.PICTURE and shape.left == 0 and shape.top == 0)
                            for index in (0, 13))
        layout = deck.slide_layouts[0]
        for element in list(deck.slides._sldIdLst):
            deck.part.drop_rel(element.rId)
            deck.slides._sldIdLst.remove(element)
    deck.core_properties.title = f'ППР Intelligence Hub · {snapshot.get("mode", "DEMO")} · выпуск {version}'
    deck.core_properties.identifier = checksum

    def slide(title, cover=False):
        item = deck.slides.add_slide(layout)
        background = backgrounds[0 if cover else 1]
        if background:
            item.shapes.add_picture(io.BytesIO(background), 0, 0, deck.slide_width, deck.slide_height)
        fill_text(item, ('LIVE · ОГРАНИЧЕННЫЙ ПИЛОТ' if snapshot.get('mode')=='LIVE' else 'ДЕМО · УЧЕБНЫЕ ДАННЫЕ') + (' · временный шаблон' if not background else ''), 0.65, 0.35, 12, 0.4, 13, True)
        fill_text(item, title, 0.65, 0.9, 12, 1.1, 30, True)
        return item

    cover = slide('ППР Intelligence Hub', True)
    fill_text(cover, f'Дайджест · версия {version}\n{snapshot["date_from"]} — {snapshot["date_to"]}\n{snapshot["coverage"]}', 0.65, 2.2, 12, 3.8, 22)
    important = [event for event in snapshot['events'] if event['id'] in snapshot['important']]
    main = slide('Главное')
    fill_text(main, '\n'.join(event['title'] for event in important) or 'Нет событий с двумя независимыми подтверждениями.', 0.65, 2, 12, 3, 21)
    for topic in snapshot['topics']:
        events = [event for event in snapshot['events'] if event['topic'] == topic]
        section = slide(TOPICS[topic])
        fill_text(section, f'Событий: {len(events)}' if events else 'За выбранный период подтвержденных событий нет.', 0.65, 2, 12, 1, 22)
        for event in events:
            item = slide(event['title'])
            fill_text(item, f'{event["publication_date"]} · {event["score"]}/100 · версия {event["version"]}', 0.65, 2.02, 12, 0.5, 16)
            summary = event['summary']
            fill_text(item, summary if len(summary) <= 225 else summary[:222].rsplit(' ', 1)[0] + '…', 0.65, 2.65, 12, 1.2, 19)
            other = ['Влияние на ППР: '+event['analysis'].get('impact_ppr','нет данных.'), 'Риски: '+event['analysis'].get('risks','нет данных.'), 'Рекомендации: '+event['analysis'].get('recommendations','нет данных.')]
            fill_text(item, '\n'.join(other), 0.65, 3.9, 12, 1.45, 15)
            for index, evidence in enumerate(event['evidence'][:3]):
                fill_text(item, f'Источник {index + 1} · {evidence["date"]}', 0.65, 5.6 + index * 0.35, 12, 0.34, 13,
                          link=public_origin + evidence['url'])
            fill_text(item, f'ID: {event["id"]}', 0.65, 7, 12, 0.3, 9)
    close = slide('Выводы и сроки')
    dates = [event['calendar']['date'] + ' · ' + event['calendar']['summary'] for event in snapshot['events'] if event.get('calendar')]
    overview=snapshot.get('overall_analysis',overall_analysis(snapshot['events']))
    fill_text(close, 'Тенденции: '+overview['trends']+'\n\nВзаимосвязи: '+overview['relationships']+'\n\nСтратегические выводы: '+overview['strategic_conclusions']+'\n\nРекомендации: '+overview['recommendations']+'\n\nКалендарь: '+('\n'.join(dates) or 'Подтвержденных сроков нет.'), 0.65, 2.0, 12, 4.7, 15)
    source_list = [item for event in snapshot['events'] for item in event['evidence']]
    for offset in range(0, max(len(source_list), 1), 9):
        refs = slide('Источники')
        for index, item in enumerate(source_list[offset:offset + 9]):
            fill_text(refs, f'{item["date"]} · {item["name"]}', 0.65, 1.95 + index * 0.53, 12, 0.5, 14,
                      link=public_origin + item['url'])
        if not source_list:
            fill_text(refs, 'Источников в пустом выпуске нет.', 0.65, 2.1, 12, 1, 20)
    output = io.BytesIO()
    deck.save(output)
    with ZipFile(output) as archive:
        if archive.testzip():
            raise ValueError('Созданный файл PowerPoint поврежден.')
    return output.getvalue()


def process_digest(job_id, token, payload):
    with db.Sessions.begin() as database:
        tick(database, job_id, token, 'persisting')
        record = database.get(Digest, payload['digest_id']) if 'digest_id' in payload else snapshot_for(database, payload)
        if not record or record.dataset not in ('DEMO','LIVE'):
            raise ValueError('Выпуск не найден.')
        identifier = record.id
    for format in payload['formats']:
        with db.Sessions.begin() as database:
            tick(database, job_id, token, 'rendering')
            record = database.get(Digest, identifier)
            if format in record.assets and blob_path(record.assets[format], 'exports', format).is_file():
                continue
        renderer = render_html if format == 'html' else render_pptx
        rendered = renderer(record.snapshot, record.version, record.snapshot_hash)
        checksum = store_blob(rendered, 'exports', format)
        with db.Sessions.begin() as database:
            tick(database, job_id, token, 'rendering')
            target = database.scalar(select(Digest).where(Digest.id == identifier).with_for_update())
            target.assets = {**target.assets, format: checksum}
    return 'ready', {'digest_id': identifier}
