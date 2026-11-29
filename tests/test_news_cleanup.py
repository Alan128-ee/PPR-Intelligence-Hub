from sqlalchemy import select

from backend import db
from backend.models import Event, EventVersion, Setting, Source
from backend.models_digest import Digest
from backend.models_jobs import Article, Coverage
from backend.models_live import LiveBudget, LiveCall
from backend.news_cleanup import clear_news


def test_cleanup_backs_up_news_and_preserves_security_and_spend(client,monkeypatch,tmp_path):
    from backend import storage
    monkeypatch.setattr(storage,'DATA',tmp_path)
    with db.Sessions.begin() as d:
        source=d.scalar(select(Source).limit(1));event=d.scalar(select(Event).limit(1))
        d.add(Article(id='cleanup-article',source_id=source.id,dataset='DEMO',canonical_url='https://fixture.ppr.invalid/cleanup',title='Старая публикация',published_at=event.publication_date,fetched_at=0,content_hash='old',excerpt='old',status='verified'))
        d.add(Coverage(source_id=source.id,date_from=event.publication_date,date_to=event.publication_date,dataset='DEMO',topic=source.topic,status='success',checked=1,cursor=1,updated=0,reason=''))
        d.add(Digest(id='cleanup-digest',dataset='DEMO',signature='cleanup-signature',snapshot_hash='cleanup-snapshot',date_from=event.publication_date,date_to=event.publication_date,version=1,created=0,snapshot={'topics':[],'events':[],'coverage':'','important':[],'template':'temporary-v1'},assets={}))
        d.add(LiveCall(id='cleanup-call',kind='manual:fetch',status='ready',reserved_micro=10,charged_micro=7,created=0,result={},usage={}))
        d.merge(LiveBudget(id=1,charged_micro=21949,sealed=True))
        d.add(Setting(key='provider:deepseek',value={'encrypted_secret':'fixture-secret'}))
        d.add(Setting(key='live_pilot_exports',value={'items':[]}))
    with db.Sessions.begin() as d:result=clear_news(d)
    assert result['backup_id'] and (tmp_path/'backups'/f"{result['backup_id']}.zip").is_file()
    with db.Sessions() as d:
        assert not list(d.scalars(select(Event))) and not list(d.scalars(select(EventVersion)))
        assert not list(d.scalars(select(Digest))) and not list(d.scalars(select(Article))) and not list(d.scalars(select(Coverage)))
        assert d.get(Setting,'live_pilot_news').value['items']==[]
        assert d.get(Setting,'provider:deepseek').value['encrypted_secret']=='fixture-secret'
        assert d.get(LiveCall,'cleanup-call').charged_micro==7 and d.get(LiveBudget,1).charged_micro==21949
        assert d.scalar(select(Source)) is not None
    assert client.get('/api/news').json()['total']==0
    assert client.get('/api/digests').json()['items']==[]
