"""Read replies for selected villas in their verified browser conversations."""
import argparse
from datetime import datetime, timedelta
import json
from pathlib import Path
import sys

from core import BALI, connect, ingest, setting, telegram_recipient
from inbox import THREAD_URL, historical, contacts
from refresh import finish as finish_channel
from search_dispatch import notify


def threads(db):
    return {r["thread"]:r["channel"] for r in db.execute("""SELECT DISTINCT d.thread,d.channel FROM drafts d
        JOIN search_cards c ON c.villa=d.villa WHERE c.review='contacted'
        AND d.channel IN ('messenger','telegram') AND d.state='sent' ORDER BY d.thread""")
        if (r["channel"]=="messenger" and THREAD_URL.fullmatch(r["thread"])) or
           (r["channel"]=="telegram" and telegram_recipient(r["thread"]))}


def make_plan(db,run,job):
    # Freeze only conversations with a real message or a confirmed outgoing.
    rows=db.execute("""WITH activity AS (
        SELECT channel,thread,stamp FROM messages WHERE direction IN ('in','out')
        UNION ALL SELECT channel,thread,stamp FROM drafts WHERE state='sent')
        SELECT t.channel,t.thread,min(a.stamp) AS since,min(t.villa) AS villa
        FROM threads t JOIN activity a USING(channel,thread)
        GROUP BY t.channel,t.thread""")
    targets={"whatsapp":{},"messenger":{}}
    for row in rows:
        channel,thread=row["channel"],row["thread"]
        if not any(c["channel"]==channel and c["thread"]==thread for c in contacts(db,row["villa"])):continue
        targets.setdefault(channel,{})[thread]=max(row["since"],setting(db,"fresh_search_from"))
    db.execute("UPDATE chat_refresh SET claimed='browser-batch' WHERE id=?",(job,))
    for channel,items in targets.items():
        db.execute("INSERT INTO browser_inbox_plan(job,run,channel,targets) VALUES(?,?,?,?)",(job,run,channel,json.dumps(items)))
        if not items:
            save_result(db,job,channel,dict(state="done",checked=0,total=0,added=0))
    return any(targets.values())


def save_result(db,job,channel,result):
    changed=db.execute("UPDATE browser_inbox_plan SET result=? WHERE job=? AND channel=? AND result=''",
                       (json.dumps(result,ensure_ascii=False),job,channel)).rowcount
    if changed and channel in ("whatsapp","messenger"):finish_channel(db,job,channel,result)


def fail_plan(db,job,reason):
    for row in db.execute("SELECT channel FROM browser_inbox_plan WHERE job=? AND result=''",(job,)).fetchall():
        save_result(db,job,row[0],dict(state="error",detail=reason))


def wake(app, chat, run, job):
    cmd=f'python3 -B browser_inbox.py {run} {job}'
    prompt=(f'Bali Villa Scout, кнопка «Обновить чаты». В villa-pipeline выполни {cmd} list. '
            'Только если active=true, открой указанные личные переписки во встроенном браузере в фоне. '
            'Открой WhatsApp Web и Facebook Messenger параллельно в фоновых вкладках. '
            'Проверяй только выданные личные диалоги, каждый с его since. Если thread — оригинал объявления, '
            'открой только личную переписку с его автором, сверь историю исходящего по этой вилле. '
            'Для Telegram проверяй только указанный личный диалог. Сохраняй видимые новые входящие и фактически отправленные исходящие небольшими партиями '
            'как JSON [{thread,stamp,body,direction}], direction — in или out по видимому автору, stamp — видимое время с часовым поясом. '
            f'Передай через stdin в {cmd} save. По завершении каждого канала выполни '
            f'{cmd} finish --channel whatsapp|messenger|telegram --checked ЧИСЛО. '
            'Включай только реально проверенные диалоги. Если канал недоступен, передай также --reason с причиной '
            'и продолжай другие каналы. Ничего не отправляй.')
    if notify(chat,prompt)!="queued":
        with app.db("work") as db:
            fail_plan(db,job,"Не удалось передать проверку во встроенный браузер.")


def execute(db,run,job,action,items=(),checked=0,channel="",reason=""):
    db.execute("BEGIN IMMEDIATE")
    r=db.execute("SELECT * FROM chat_refresh WHERE id=?",(job,)).fetchone()
    if not r or setting(db,"paused")!="0":return {"active":False}
    batch=r["claimed"]=="browser-batch"
    age=datetime.now(BALI)-datetime.fromisoformat(r["started"])
    if batch:
        if setting(db,"last_manual_refresh")!=job or age>=timedelta(minutes=60):return {"active":False}
        plans={p["channel"]:json.loads(p["targets"]) for p in db.execute(
            "SELECT channel,targets FROM browser_inbox_plan WHERE job=? AND run=? AND result=''",(job,run))}
        if not plans:return {"active":False}
        routes={t:ch for ch,group in plans.items() for t in group}
        since={t:stamp for group in plans.values() for t,stamp in group.items()}
    else:
        newest=db.execute("SELECT id FROM chat_refresh ORDER BY rowid DESC LIMIT 1").fetchone()[0]
        if (job!=newest or r["claimed"]!="browser" or r["messenger"] or setting(db,"run_id")!=run or age>=timedelta(minutes=5)):
            return {"active":False}
        routes=threads(db)
        since={t:db.execute("""SELECT min(d.stamp) FROM drafts d JOIN search_cards c ON c.villa=d.villa
            WHERE d.channel=? AND d.thread=? AND d.state='sent' AND c.review='contacted'""",(ch,t)).fetchone()[0] for t,ch in routes.items()}
    if action=="list":return {"active":True,"since":since,"channels":routes}
    if action=="finish":
        if batch and channel not in plans:raise ValueError("Выберите открытый канал проверки")
        total=len(plans[channel]) if batch else len(routes)
        if not 0<=checked<=total:raise ValueError("Проверьте число прочитанных диалогов")
        added=db.execute("""SELECT count(*) FROM browser_refresh_messages b JOIN messages m ON m.id=b.message
            WHERE b.job=? AND m.direction='in' AND (?='' OR m.channel=?)""",(job,channel,channel)).fetchone()[0]
        result=dict(state="done" if checked==total else "partial",checked=checked,total=total,added=added)
        if reason:result["detail"]=reason[:300]
        if batch:save_result(db,job,channel,result)
        else:finish_channel(db,job,"messenger",dict(result,channels=sorted(set(routes.values()))))
        return {"finished":True}
    if not isinstance(items,list):raise ValueError("Нужен массив сообщений")
    for item in items:
        route=item["thread"];stamp=datetime.fromisoformat(item["stamp"]);body=item["body"].strip()
        if route not in since or stamp.tzinfo is None or not body:raise ValueError("Проверьте диалог, текст и время")
        if stamp<datetime.fromisoformat(since[route]).replace(second=0,microsecond=0):continue
        stamp=stamp.astimezone(BALI).isoformat(timespec="seconds")
        channel=routes[route]
        direction=item.get("direction","in") if batch else "in"
        if direction not in ("in","out"):raise ValueError("Проверьте направление сообщения")
        # The browser often displays minutes, while an archive receipt has seconds.
        same=db.execute("""SELECT 1 FROM messages WHERE channel=? AND thread=? AND direction=? AND body=?
            AND (stamp=? OR (? AND substr(stamp,1,16)=?))""",
            (channel,route,direction,body,stamp,stamp[17:19]=="00",stamp[:16])).fetchone()
        if same:continue
        m=dict(channel=channel,thread=route,stamp=stamp,body=body,direction=direction)
        mid=ingest(db,m,history=historical(db,m))
        if mid:db.execute("INSERT OR IGNORE INTO browser_refresh_messages(job,message) VALUES(?,?)",(job,mid))
    return {"saved":True}


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run");parser.add_argument("job")
    parser.add_argument("action",choices=("list","save","finish"));parser.add_argument("--checked",type=int,default=0)
    parser.add_argument("--channel",choices=("whatsapp","messenger","telegram"),default="");parser.add_argument("--reason",default="")
    args=parser.parse_args()
    with connect(Path(__file__).resolve().parent/"var/work.sqlite") as db:
        print(json.dumps(execute(db,**vars(args),items=json.load(sys.stdin) if args.action=="save" else ()),ensure_ascii=False))
