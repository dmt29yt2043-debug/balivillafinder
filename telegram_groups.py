"""Import dated public group posts discovered in Telegram Web for the current search."""
import argparse
import json
import sys
from datetime import datetime

from app import App, BASE
from core import BALI, setting
from inputs import scan_channel
from search_profile import criteria
from search_progress import terminal
from service_limits import restrict,restriction
from telegram_sources import WEB_PENDING, channel_handle, ordinary_channel, publication_floor


def execute(app,run,action,handle="",numbers=None,reason="",restricted=False,until=""):
    with app.db("work") as db:
        if setting(db,"run_id")!=run or setting(db,"paused")!="0" or terminal(db):
            return {"active":False}
        sources=[dict(r) for r in db.execute("SELECT * FROM sources") if ordinary_channel(r["url"])]
        finished=json.loads(setting(db,"progress_sources","{}"))
        floor=publication_floor(criteria(db,for_run=True),datetime.now(BALI).date()).isoformat()
        held=restriction(db,"telegram")
    if action=="list":
        # The browser can arrive before the background worker has identified the groups.
        for src in sources:
            if src["url"] not in finished and (held or src["error"]!=WEB_PENDING):
                scan_channel(app,src,run,reason=held)
        with app.db("work") as db:
            if setting(db,"run_id")!=run or setting(db,"paused")!="0" or terminal(db):
                return {"active":False}
            groups=[] if restriction(db,"telegram") else [dict(r) for r in db.execute("SELECT url,title FROM sources WHERE error=?",(WEB_PENDING,))]
        return {"active":True,"from":floor,"groups":groups}
    src=next((s for s in sources if channel_handle(s["url"]).lower()==handle.lower()),None)
    if not src:raise ValueError("Группа отсутствует в задании")
    if src["url"] in finished and not finished[src["url"]]:return {"complete":True}
    if src["error"]!=WEB_PENDING and not finished.get(src["url"]):
        raise ValueError("Источник ещё не ожидает проверки в Telegram Web")
    if action=="error" and not reason.strip():raise ValueError("Укажи причину неполной проверки")
    if action=="error" and restricted:
        with app.db("work") as db:restrict(db,"telegram",reason,until)
    return scan_channel(app,src,run,numbers=numbers,reason=reason,recheck=True) or {"active":False}


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run")
    parser.add_argument("action",choices=("list","save","error"))
    parser.add_argument("handle",nargs="?",default="")
    parser.add_argument("--reason",default="")
    parser.add_argument("--restricted",action="store_true");parser.add_argument("--until",default="")
    args=parser.parse_args()
    print(json.dumps(execute(App(BASE/"var"),**vars(args),numbers=json.load(sys.stdin) if args.action=="save" else None),
                     ensure_ascii=False))
