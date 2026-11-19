from alembic import op

from backend.models_jobs import Article, Coverage, Job

revision = '0002'
down_revision = '0001'


def upgrade():
    for model in (Job, Coverage, Article):
        model.__table__.create(op.get_bind())


def downgrade():
    for model in (Article, Coverage, Job):
        model.__table__.drop(op.get_bind())
