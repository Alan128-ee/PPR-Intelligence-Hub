from alembic import op

from backend.models_digest import Digest

revision = '0004'
down_revision = '0003'


def upgrade():
    Digest.__table__.create(op.get_bind())


def downgrade():
    Digest.__table__.drop(op.get_bind())
