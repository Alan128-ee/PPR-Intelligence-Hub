from datetime import date, timedelta
from typing import Literal

from fastapi import HTTPException

from backend.config import today

Topic = Literal['company', 'fuel', 'competitors', 'law']


def fail(status, code, message):
    raise HTTPException(status, {'code': code, 'message': message})


def period(start: date | None, end: date | None, days: int = 30):
    end = end or today()
    if not start:
        start = max(date.min, end - timedelta(days=min(days - 1, end.toordinal() - 1)))
    if not start <= end <= today():
        fail(422, 'INVALID_PERIOD', 'Проверьте даты периода. Будущие даты не допускаются.')
    return start, end
