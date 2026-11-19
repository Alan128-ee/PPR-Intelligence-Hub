from alembic import op

from backend.models_admin import AdminSession, Audit, DocumentRecord, PromptVersion

revision = '0005'
down_revision = '0004'
TABLES = (AdminSession, Audit, DocumentRecord, PromptVersion)


def upgrade():
    for model in TABLES:
        model.__table__.create(op.get_bind())


def downgrade():
    for model in reversed(TABLES):
        model.__table__.drop(op.get_bind())
