"""Запускать вручную внутри backend-контейнера; платных вызовов не выполняет."""
import json
from backend import db
from backend.news_cleanup import clear_news


def main():
    with db.Sessions.begin() as database:
        result=clear_news(database)
    print(json.dumps(result,ensure_ascii=False,sort_keys=True))


if __name__=='__main__':main()
