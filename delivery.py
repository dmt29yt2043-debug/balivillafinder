"""Future live delivery. No default grant or automatic activation exists."""
import argparse
from datetime import datetime, timedelta
from pathlib import Path
from service_limits import restriction

from core import BALI, confirmed_by_receipt, change, connect, log, now, put, setting, uid

def enabled(db):
    limit=setting(db,"delivery_until")
    return bool(limit and datetime.fromisoformat(limit)>datetime.now(BALI) and setting(db,"paused")!="1")

def lease(db,channel,thread,manual_only=False):
    if channel in ("whatsapp","messenger","telegram") and restriction(db,channel):return {}
    if setting(db,"paused")=="1" or setting(db,"contact_transport")=="browser":return {}
    waiting=db.execute("SELECT id FROM drafts WHERE channel=? AND thread=? AND state IN ('inflight','uncertain')",(channel,thread)).fetchone()
    if waiting:return {}
    row=db.execute("""SELECT d.* FROM drafts d LEFT JOIN villas v ON d.villa=v.id LEFT JOIN manual_replies r ON r.id=d.id
        WHERE d.state='armed' AND d.channel=? AND d.thread=?
        AND ((r.id IS NOT NULL AND r.expires>?) OR (r.id IS NULL AND ? AND coalesce(v.closed,0)=0
             AND coalesce(v.offer_review,'') NOT IN ('pending','skipped','awaiting_details')
             AND (v.id IS NOT NULL OR NOT EXISTS (SELECT 1 FROM threads t JOIN villas a ON a.id=t.villa
                 WHERE t.channel=d.channel AND t.thread=d.thread AND a.offer_review IN ('pending','awaiting_details')))))
        ORDER BY d.stamp LIMIT 1""",(channel,thread,now(),int(not manual_only and enabled(db)))).fetchone()
    if not row:return {}
    db.execute("UPDATE drafts SET state='inflight' WHERE id=?",(row["id"],))
    return {"id":row["id"],"body":row["body"]}

def report(db,channel,thread,key,verified):
    row=db.execute("SELECT * FROM drafts WHERE id=? AND channel=? AND thread=? AND state IN ('inflight','uncertain')",(key,channel,thread)).fetchone()
    if not row:return {}
    db.execute("UPDATE drafts SET state=? WHERE id=?",("sent" if verified else "uncertain",key))
    if verified and row["villa"]:
        confirmed_by_receipt(db,key)
        if row["purpose"]=="Подтверждение":
            for p in db.execute("SELECT * FROM proposals WHERE villa=? AND state='recorded'",(row["villa"],)):
                if uid(row["villa"],p["id"],"Подтверждение")==key:
                    db.execute("UPDATE proposals SET state='confirmed' WHERE id=?",(p["id"],))
                    change(db,row["villa"],"Встреча подтверждена в переписке",visit="confirmed")
        elif row["purpose"]!="Ответ из карточки":change(db,row["villa"],"Сообщение отправлено, ждём ответа")
    log(db,"Отправка","Исходящее проверено" if verified else "Неясный результат, повтор заблокирован")
    return {}

def main():
    parser=argparse.ArgumentParser(description="Отдельное разрешение для будущего сеанса. В обычном запуске отправка отключена.")
    parser.add_argument("--draft",required=True,help="ID одного проверенного черновика")
    parser.add_argument("--minutes",type=int,default=10,choices=range(1,61),metavar="1–60")
    args=parser.parse_args()
    db=connect(Path(__file__).resolve().parent/"var"/"work.sqlite")
    row=db.execute("SELECT * FROM drafts WHERE id=? AND state='draft'",(args.draft,)).fetchone()
    if not row or not row["thread"]:raise SystemExit("Нет нового черновика с привязанным диалогом")
    print(row["channel"],row["thread"],"\n",row["body"])
    if input("Введите «РАЗРЕШАЮ ОТПРАВКУ», чтобы отправить этот текст реальному адресату: ")!="РАЗРЕШАЮ ОТПРАВКУ":return
    with db:
        db.execute("UPDATE drafts SET state='draft' WHERE state='armed'")
        db.execute("UPDATE drafts SET state='armed' WHERE id=? AND state='draft'",(args.draft,))
        put(db,"delivery_until",(datetime.now(BALI)+timedelta(minutes=args.minutes)).isoformat())
    db.close()
if __name__=="__main__":main()

