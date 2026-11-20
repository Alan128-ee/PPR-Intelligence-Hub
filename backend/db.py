from sqlalchemy import create_engine, event
from sqlalchemy.orm import DeclarativeBase, sessionmaker

from backend.config import DATA, DATABASE_URL


class Base(DeclarativeBase):
    pass


def make_engine(url):
    sqlite = url.startswith('sqlite:')
    result = create_engine(url, pool_pre_ping=True, connect_args={'timeout': 15} if sqlite else {})
    if sqlite:
        @event.listens_for(result, 'connect')
        def configure_sqlite(connection, _record):
            connection.execute('PRAGMA foreign_keys=ON')
            connection.execute('PRAGMA journal_mode=WAL')
    return result


DATA.mkdir(parents=True, exist_ok=True)
engine = make_engine(DATABASE_URL)
Sessions = sessionmaker(engine, expire_on_commit=False)


def session():
    with Sessions() as database:
        yield database
        if database.info.pop('public_projection_pending',False):database.commit()
