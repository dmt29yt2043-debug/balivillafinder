"""Refresh intervals shared by all devices, stored in the Mac's work database."""
from datetime import datetime, timedelta

from core import BALI, put, setting

KINDS=("chats","search")
MINUTES=(0,2,5,10,15,30,60,120,240)


def read(db):
    return {kind:{"minutes":int(setting(db,"interval:"+kind,"0")),
                  "next":setting(db,"next:"+kind)} for kind in KINDS}


def advance(db,kind,minutes,clock):
    next_time=(clock+timedelta(minutes=minutes)).isoformat(timespec="seconds") if minutes else ""
    put(db,"next:"+kind,next_time)


def configure(db,kind,minutes):
    if kind not in KINDS or type(minutes) is not int or minutes not in MINUTES:
        raise ValueError("Выбери частоту обновления из списка")
    put(db,"interval:"+kind,str(minutes))
    advance(db,kind,minutes,datetime.now(BALI))


def due(options,clock):
    return bool(options["minutes"] and options["next"] and datetime.fromisoformat(options["next"])<=clock)


def claim(db,kind,scheduled):
    """Called within the transaction that starts or coalesces the corresponding job."""
    options=read(db)[kind]
    clock=datetime.now(BALI)
    if scheduled and not due(options,clock):return False
    if options["minutes"]:advance(db,kind,options["minutes"],clock)
    return True
