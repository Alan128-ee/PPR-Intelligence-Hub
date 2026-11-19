from uuid import NAMESPACE_URL, uuid5

from sqlalchemy import select

from backend.config import MODE
from backend.models import Source

CATALOG = (
    ('Индекс цен ППР', 'https://www.petrolplus.ru/fuelindex/', 'fuel'),
    ('Росстат', 'https://rosstat.gov.ru/', 'fuel'),
    ('Петербургская биржа', 'https://spimex.com/', 'fuel'),
    ('Минэнерго', 'https://minenergo.gov.ru/', 'fuel'),
    ('ФАС', 'https://fas.gov.ru/', 'fuel'),
    ('Роснефть', 'https://www.rosneft.ru/', 'fuel'),
    ('Газпром нефть', 'https://www.gazprom-neft.ru/', 'fuel'),
    ('Официальное опубликование правовых актов', 'https://publication.pravo.gov.ru/', 'law'),
    ('Система обеспечения законодательной деятельности', 'https://sozd.duma.gov.ru/', 'law'),
    ('ФНС', 'https://www.nalog.gov.ru/', 'law'),
    ('Минфин', 'https://minfin.gov.ru/', 'law'),
    ('Минтранс', 'https://mintrans.gov.ru/', 'law'),
    ('Банк России', 'https://www.cbr.ru/', 'law'),
    ('Автодор', 'https://russianhighways.ru/', 'law'),
    ('Кардекс', 'https://cardex.ru/', 'competitors'),
    ('Мастерс', 'https://masters.ru/', 'competitors'),
    ('Инфорком', 'https://www.inforkom.ru/', 'competitors'),
    ('Яндекс Заправки', 'https://zapravki.yandex.ru/', 'competitors'),
    ('Новости ППР', 'https://www.petrolplus.ru/about-company/news/', 'company'),
    ('VC.ru', 'https://vc.ru/', 'company'),
)
FIXTURE_HOST = 'fixture.ppr.invalid'


def seed_catalog(database):
    existing = set(database.scalars(select(Source.section_url).where(Source.dataset == MODE)))
    for name, url, topic in CATALOG:
        if url not in existing:
            database.add(Source(id=str(uuid5(NAMESPACE_URL, url)), dataset=MODE, name=name, section_url=url, topic=topic,
                                enabled=False, status='pending', trust=0, access_policy='Кандидат. Раздел и условия доступа не проверены.'))
    for topic in ('company', 'fuel', 'competitors', 'law'):
        url = f'https://{FIXTURE_HOST}/{topic}.rss'
        if url not in existing:
            database.add(Source(id=str(uuid5(NAMESPACE_URL, url)), dataset=MODE, name=f'Учебный источник: {topic}',
                                section_url=url, topic=topic, kind='rss', trust=2, enabled=True, status='fixture', access_policy='Локальный учебный RSS.'))
