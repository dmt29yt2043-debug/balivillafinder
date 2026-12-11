"""Persist explicit platform restrictions across jobs, devices and restarts."""
import argparse
from datetime import datetime
import json
from pathlib import Path

from core import BALI, connect, put, setting


def provider(name):
    return {"messenger":"facebook","facebook":"facebook","whatsapp":"whatsapp","telegram":"telegram"}[name]


def restriction(db,channel):
    hold=json.loads(setting(db,"service_hold:"+provider(channel),"{}"))
    if not hold:return ""
    until=hold.get("until")
    if until and datetime.fromisoformat(until)<=datetime.now(BALI):return ""
    return "Проверки и отправка приостановлены. "+hold["reason"]


def restrict(db,channel,reason,until=""):
    if not reason.strip():raise ValueError("Нужна причина, показанная сервисом")
    if until:
        deadline=datetime.fromisoformat(until)
        if deadline.tzinfo is None:raise ValueError("Укажите часовой пояс срока ограничения")
        until=deadline.astimezone(BALI).isoformat(timespec="seconds")
    key="service_hold:"+provider(channel)
    if restriction(db,channel):
        previous=json.loads(setting(db,key))
        if not previous["until"] or (until and previous["until"]>=until):return
    put(db,key,json.dumps({"reason":reason[:300],"until":until},ensure_ascii=False))


BROWSER_GUIDANCE=("Если сам сервис показывает ограничение частоты, блокировку аккаунта или проверку безопасности, "
    "останови обращения к нему. При записи причины добавь --restricted и, если сервис указал срок, "
    "--until с датой и часовым поясом ISO 8601. Не переходи на другой канал для той же отправки. ")


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action",choices=("status","resume"))
    parser.add_argument("channel",choices=("facebook","whatsapp","telegram"))
    args=parser.parse_args()
    with connect(Path(__file__).resolve().parent/"var/work.sqlite") as db:
        if args.action=="resume":put(db,"service_hold:"+provider(args.channel),"{}")
        print(restriction(db,args.channel) or "Пауза снята")
