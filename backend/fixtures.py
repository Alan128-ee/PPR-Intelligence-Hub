from datetime import date

from backend.config import MODE
from backend.models import Event, EventVersion

FIXTURE_DAY = date(2026, 11, 12)
FIXTURE_ID = 'demo-fuel-prices'


def seed(database):
    if database.get(Event, FIXTURE_ID):
        return
    evidence = [{'id': 'seed-fuel', 'name': 'Локальная учебная публикация', 'url': '/api/demo/evidence/seed-fuel',
                 'date': FIXTURE_DAY.isoformat(), 'claim': 'В учебном примере опубликован обзор стоимости топлива.'}]
    data = {'evidence': evidence, 'products': ['fuel-cards'], 'important': False,
            'analysis': {'limitations': 'Учебное событие. Нет данных о реальном рынке.'}}
    event = Event(id=FIXTURE_ID, dataset=MODE, event_key=FIXTURE_ID, topic='fuel', publication_date=FIXTURE_DAY,
                  title='Учебный обзор стоимости топлива', summary='Локальный пример для проверки ленты. Не содержит данных о реальном рынке.',
                  score=62, content_hash='fixture-v1', status='published', version=1, data=data)
    database.add(event)
    database.flush()
    database.add(EventVersion(event_id=event.id, version=1, snapshot=event_record(event)))


def event_record(event):
    return {'id': event.id, 'mode': event.dataset, 'topic': event.topic, 'publication_date': event.publication_date.isoformat(),
            'title': event.title, 'summary': event.summary, 'score': event.score, 'version': event.version,
            'status': event.status, **event.data}
