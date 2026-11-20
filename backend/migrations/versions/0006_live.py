from alembic import op
from backend.models_live import LiveBudget, LiveCall
revision = '0006'
down_revision = '0005'


def upgrade():
    for model in (LiveBudget, LiveCall): model.__table__.create(op.get_bind())
    op.execute(LiveBudget.__table__.insert().values(id=1, charged_micro=0, sealed=False))


def downgrade():
    for model in (LiveCall, LiveBudget): model.__table__.drop(op.get_bind())
