from alembic import op

from backend.models_search import EventEmbedding, SearchStat

revision = '0003'
down_revision = '0002'


def upgrade():
    for model in (EventEmbedding, SearchStat):
        model.__table__.create(op.get_bind())
    if op.get_context().dialect.name == 'postgresql':
        op.execute("CREATE INDEX ix_events_russian_fts ON events USING gin(to_tsvector('russian', title || ' ' || summary))")
        op.execute('CREATE INDEX ix_event_vector ON event_embeddings USING hnsw (embedding vector_cosine_ops)')


def downgrade():
    if op.get_context().dialect.name == 'postgresql':
        op.drop_index('ix_events_russian_fts', table_name='events')
    for model in (SearchStat, EventEmbedding):
        model.__table__.drop(op.get_bind())
