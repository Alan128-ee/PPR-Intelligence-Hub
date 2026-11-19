from alembic import command
from alembic.config import Config

from backend.config import ROOT
from backend.catalog import seed_catalog
from backend.db import Sessions
from backend.fixtures import seed


def initialize():
    config = Config(str(ROOT / 'alembic.ini'))
    config.set_main_option('script_location', str(ROOT / 'backend' / 'migrations'))
    command.upgrade(config, 'head')
    with Sessions.begin() as database:
        seed(database)
        seed_catalog(database)


if __name__ == '__main__':
    initialize()
