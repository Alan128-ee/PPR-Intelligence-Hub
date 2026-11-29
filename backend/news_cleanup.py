"""Одноразовая безопасная очистка новостей после резервного копирования."""
import json
from sqlalchemy import delete, func, select

from backend.backups import build_backup
from backend.models import Event, EventVersion, Setting, Source
from backend.models_digest import Digest
from backend.models_jobs import Article, Coverage, Job
from backend.models_live import LiveBudget, LiveCall


NEWS_SETTING_KEYS = (
    'live_pilot_exports', 'live_pilot_archive_before_v4', 'live_unverified_candidates',
    'public_live_projection', 'live_acceptance_campaign', 'live_acceptance_results',
    'live_acceptance_campaign_v4', 'live_acceptance_results_v4', 'live_acceptance_review',
)


def clear_news(database):
    active=database.scalar(select(Job.id).where(Job.status.in_(['queued','running']),Job.kind.in_(['refresh','manual_refresh','digest','export'])).limit(1))
    if active:raise RuntimeError('Сначала дождитесь завершения или отмените активные задачи новостей и дайджестов.')
    before={
        'events':database.scalar(select(func.count()).select_from(Event)),
        'versions':database.scalar(select(func.count()).select_from(EventVersion)),
        'digests':database.scalar(select(func.count()).select_from(Digest)),
        'articles':database.scalar(select(func.count()).select_from(Article)),
        'coverage':database.scalar(select(func.count()).select_from(Coverage)),
    }
    preserved={
        'sources':database.scalar(select(func.count()).select_from(Source)),
        'live_calls':database.scalar(select(func.count()).select_from(LiveCall)),
        'budget_micro':(database.get(LiveBudget,1).charged_micro if database.get(LiveBudget,1) else 0),
        'provider_settings':database.scalar(select(func.count()).select_from(Setting).where(Setting.key.like('provider:%'))),
    }
    backup_id=build_backup(database)
    database.execute(delete(EventVersion))
    database.execute(delete(Event))
    database.execute(delete(Digest))
    database.execute(delete(Article))
    database.execute(delete(Coverage))
    database.execute(delete(Setting).where(Setting.key.in_(NEWS_SETTING_KEYS)))
    database.merge(Setting(key='live_pilot_news',value={'mode':'LIVE','items':[],
        'coverage':'Новости очищены для повторного сбора с новой версией аналитики.'}))
    return {'backup_id':backup_id,'deleted':before,'preserved':preserved}


def main():
    from backend import db
    with db.Sessions.begin() as database:result=clear_news(database)
    print(json.dumps(result,ensure_ascii=False,sort_keys=True))


if __name__=='__main__':main()
