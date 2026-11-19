from alembic import op
import sqlalchemy as sa

revision = '0001'
down_revision = None


def upgrade():
    if op.get_context().dialect.name == 'postgresql':
        op.execute('CREATE EXTENSION IF NOT EXISTS vector')
    op.create_table('sources',
                    sa.Column('id', sa.String(36), primary_key=True), sa.Column('dataset', sa.String(8), nullable=False),
                    sa.Column('name', sa.String(150), nullable=False), sa.Column('section_url', sa.String(2048), nullable=False),
                    sa.Column('topic', sa.String(20), nullable=False), sa.Column('kind', sa.String(20), nullable=False),
                    sa.Column('trust', sa.Integer, nullable=False), sa.Column('enabled', sa.Boolean, nullable=False),
                    sa.Column('status', sa.String(20), nullable=False), sa.Column('last_checked', sa.String(40)),
                    sa.Column('last_success', sa.String(40)), sa.Column('access_policy', sa.String(180), nullable=False),
                    sa.Column('frequency', sa.String(20), nullable=False), sa.UniqueConstraint('dataset', 'section_url'))
    op.create_table('events',
                    sa.Column('id', sa.String(36), primary_key=True), sa.Column('dataset', sa.String(8), nullable=False),
                    sa.Column('event_key', sa.String(64), nullable=False), sa.Column('topic', sa.String(20), nullable=False),
                    sa.Column('publication_date', sa.Date, nullable=False), sa.Column('title', sa.String(200), nullable=False),
                    sa.Column('summary', sa.Text, nullable=False), sa.Column('score', sa.Integer, nullable=False),
                    sa.Column('status', sa.String(20), nullable=False), sa.Column('version', sa.Integer, nullable=False),
                    sa.Column('content_hash', sa.String(64), nullable=False), sa.Column('data', sa.JSON, nullable=False),
                    sa.UniqueConstraint('dataset', 'event_key'), sa.CheckConstraint('score BETWEEN 0 AND 100'))
    op.create_table('event_versions',
                    sa.Column('event_id', sa.String(36), sa.ForeignKey('events.id', ondelete='CASCADE'), primary_key=True),
                    sa.Column('version', sa.Integer, primary_key=True), sa.Column('snapshot', sa.JSON, nullable=False))
    op.create_table('settings', sa.Column('key', sa.String(80), primary_key=True), sa.Column('value', sa.JSON, nullable=False))
    for table, fields in {'sources': ('dataset', 'topic'), 'events': ('dataset', 'topic', 'publication_date', 'status')}.items():
        for field in fields:
            op.create_index(f'ix_{table}_{field}', table, [field])


def downgrade():
    for table in ('settings', 'event_versions', 'events', 'sources'):
        op.drop_table(table)
