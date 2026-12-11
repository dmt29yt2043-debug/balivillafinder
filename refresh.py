"""Refresh registered villa conversations without entering personal chats."""
from datetime import datetime, timedelta
import json
import secrets
import sqlite3
import threading
import update_schedule

from core import BALI, ingest, now, put, setting
from inbox import PHONE, THREAD_URL, archive_read, historical
from chat_viewings import reconcile_whatsapp

MESSENGER_MANUAL = "Фоновая проверка охватывает только WhatsApp."

def summary(db, job=None):
    manual=setting(db,"last_manual_refresh")
    row=db.execute("SELECT * FROM chat_refresh WHERE id=?",(job or manual,)).fetchone()
    if row is None:
        row=db.execute("SELECT * FROM chat_refresh ORDER BY rowid DESC LIMIT 1").fetchone()
    if not row:return {}
    batch=row["claimed"]=="browser-batch"
    stale=datetime.now(BALI)-datetime.fromisoformat(row["started"])>timedelta(minutes=60 if batch else 5)
    out={"id":row["id"],"started":row["started"],"manual":row["id"]==manual or row["claimed"] in ("browser","browser-batch")}
    for ch in ("whatsapp","messenger"):
        out[ch]=json.loads(row[ch]) if row[ch] else {"state":"offline" if stale else "pending","detail":"Нет ответа от подключения" if stale else "Проверяем чаты…"}
    if batch:
        for plan in db.execute("SELECT channel,targets,result FROM browser_inbox_plan WHERE job=?",(row["id"],)):
            if plan["result"]:
                out[plan["channel"]]=json.loads(plan["result"])
            else:
                targets=json.loads(plan["targets"])
                count=len(targets)
                checked=db.execute("SELECT count(*) FROM browser_inbox_visits WHERE channel=? AND job=?",
                    (plan["channel"],row["id"])).fetchone()[0]
                out[plan["channel"]]=dict(state="offline" if stale else "pending",total=count,checked=checked,
                    detail="Время проверки истекло." if stale else f"Проверено диалогов · {checked} из {count}")
        return out
    messenger=out["messenger"]
    if (messenger.get("state")=="offline" and not row["claimed"] and setting(db,"contact_transport")=="browser"
        and messenger.get("detail","").startswith("Расширение Яндекс Браузера")):
        out["messenger"]=dict(state="skipped",detail=MESSENGER_MANUAL)
    unmeasured={ch for ch in ("whatsapp","messenger") if out[ch].get("state") in ("offline","skipped")}
    if unmeasured:
        # Automatic WhatsApp checks can leave Messenger unattempted. Keep its
        # most recent measured result visible alongside the current status.
        history=db.execute("SELECT started,whatsapp,messenger FROM chat_refresh WHERE id<>? ORDER BY rowid DESC LIMIT 99",(row["id"],))
        for earlier in history:
            for channel in tuple(unmeasured):
                previous=json.loads(earlier[channel] or "{}")
                if (previous.get("checked") or 0)>0:
                    out[channel]["previous"]={**previous,"started":earlier["started"]}
                    unmeasured.remove(channel)
            if not unmeasured:break
    return out

def finish(db,job,channel,result):
    if channel not in ("whatsapp","messenger"):raise ValueError("Неизвестный канал")
    if channel=="whatsapp" and result.get("checked"):
        reconcile_whatsapp(db)
    db.execute("UPDATE chat_refresh SET "+channel+"=? WHERE id=? AND "+channel+" NOT LIKE '%stopped%'",(json.dumps(result,ensure_ascii=False),job))

def whatsapp_threads(db):
    return [row[0] for row in db.execute("""SELECT thread FROM messages WHERE channel='whatsapp'
        UNION SELECT thread FROM drafts WHERE channel='whatsapp' AND state='sent'
        INTERSECT SELECT thread FROM threads WHERE channel='whatsapp'""") if PHONE.fullmatch(row[0] or "")]

def sync_archive_thread(app,phone,since,job=None):
    """Import the Mac's copy without contacting WhatsApp or completing a Web check."""
    clock=datetime.now(BALI)
    key="wa_archive:"+phone
    with app.db("work") as db:
        if setting(db,"paused")=="1":return ""
        db.execute("BEGIN IMMEDIATE")
        run=setting(db,"run_id")
        stamp=setting(db,key+":checked")
        denied=setting(db,"wa_archive_unavailable_at")
        if denied and clock-datetime.fromisoformat(denied)<timedelta(minutes=5):return stamp
        attempt=setting(db,key+":attempt")
        if attempt and clock-datetime.fromisoformat(attempt)<timedelta(seconds=30):return stamp
        put(db,key+":attempt",clock.isoformat())
        cursor=setting(db,key+":last_message")
    start=datetime.fromisoformat(since)
    if not start.tzinfo:start=start.replace(tzinfo=BALI)
    if cursor:start=max(start,datetime.fromisoformat(cursor)-timedelta(minutes=10))
    try:
        batches,missing=archive_read([phone],start)
    except (OSError,sqlite3.Error) as exc:
        if isinstance(exc,PermissionError) or any(s in str(exc).lower() for s in ("denied","not permitted","unable to open")):
            with app.db("work") as db:put(db,"wa_archive_unavailable_at",clock.isoformat())
        return stamp
    if phone in missing or phone not in batches:return stamp
    with app.db("work") as db:
        db.execute("BEGIN IMMEDIATE")
        if setting(db,"paused")=="1" or setting(db,"run_id")!=run:return stamp
        if not db.execute("SELECT 1 FROM threads WHERE channel='whatsapp' AND thread=?",(phone,)).fetchone():return stamp
        for msg in batches[phone]:
            mid=ingest(db,msg,history=historical(db,msg))
            if mid and job:
                db.execute("""INSERT OR IGNORE INTO browser_refresh_messages(job,message)
                    SELECT id,? FROM chat_refresh WHERE id=?""",(mid,job))
        if batches[phone]:
            latest=max(msg["stamp"] for msg in batches[phone])
            put(db,key+":last_message",max(latest,setting(db,key+":last_message")))
        reconcile_whatsapp(db,phone,clock)
        stamp=clock.isoformat(timespec="seconds")
        put(db,key+":checked",stamp)
        return stamp

def sync_open_conversation(app,villa):
    with app.db("work") as db:
        routes=db.execute("""SELECT t.thread,min(a.stamp) FROM threads t JOIN (
            SELECT channel,thread,stamp FROM messages WHERE direction IN ('in','out')
            UNION ALL SELECT channel,thread,stamp FROM drafts WHERE state='sent'
            ) a USING(channel,thread) WHERE t.villa=? AND t.channel='whatsapp' GROUP BY t.thread""",(villa,)).fetchall()
        floor=setting(db,"fresh_search_from")
    stamps=[sync_archive_thread(app,phone,max(since,floor)) for phone,since in routes if since and PHONE.fullmatch(phone)]
    return max(stamps,default="")

def sync_planned_whatsapp(app,job):
    with app.db("work") as db:
        plan=db.execute("SELECT targets FROM browser_inbox_plan WHERE job=? AND channel='whatsapp' AND result=''",(job,)).fetchone()
    for phone,since in json.loads(plan[0] if plan else "{}").items():
        sync_archive_thread(app,phone,since,job)

def read_whatsapp(app,job):
    with app.db("work") as db:
        if setting(db,"paused")=="1":return {}
        run_id=setting(db,"run_id")
        phones=whatsapp_threads(db)
        start=setting(db,"fresh_search_from") or setting(db,"inbox_from") or setting(db,"sheet_read")[:10] or datetime.now(BALI).date().isoformat()
        since=datetime.fromisoformat(start)
        if since.tzinfo is None:since=since.replace(tzinfo=BALI)
    batches,missing=archive_read(phones,since)
    with app.db("work") as db:
        if setting(db,"paused")=="1" or setting(db,"run_id")!=run_id:return {}
        added=0
        for rows in batches.values():
            for m in sorted(rows,key=lambda r:r["stamp"]):
                if ingest(db,m,history=historical(db,m)):added+=1
        info=dict(state="partial" if missing else "done",checked=len(batches),total=len(phones),added=added,
                  missing=["+"+p for p in missing],detail="")
        finish(db,job,"whatsapp",info)
        put(db,"health:WhatsApp на Mac",now()+" · чатов "+str(len(batches))+" из "+str(len(phones)))
        return info

def whatsapp_refresh(app,job):
    try:
        read_whatsapp(app,job)
    except Exception as exc:
        with app.db("work") as db:
            denied=isinstance(exc,PermissionError) or "authorization denied" in str(exc).lower() or "not permitted" in str(exc).lower()
            detail=("У фоновой панели нет доступа к истории WhatsApp на Mac. Для проверки в WhatsApp Web нажми «Обновить чаты»." if denied
                    else "Не удалось прочитать историю WhatsApp на Mac: "+str(exc)[:150])
            finish(db,job,"whatsapp",dict(state="error",detail=detail,webFallback=True))

def begin(app,mode,user_requested=False,scheduled=False):
    dispatch=None
    with app.db(mode) as db:
        db.execute("BEGIN IMMEDIATE")
        use_browser=mode=="work" and user_requested and setting(db,"contact_transport")=="browser"
        if not update_schedule.claim(db,"chats",scheduled):return {}
        if setting(db,"paused")=="1" and not use_browser:
            if scheduled:return {}
            raise ValueError("Прогон остановлен")
        if use_browser:
            from outreach import recover_outbox
            recover_outbox(db)
            app.outbox_ready.set()
        latest=db.execute("SELECT id FROM chat_refresh ORDER BY rowid DESC LIMIT 1").fetchone()
        prev=summary(db,latest[0]) if latest else {}
        if prev and any(prev.get(c,{}).get("state")=="pending" for c in ("whatsapp","messenger","telegram")):
            if not user_requested or prev["manual"]:return prev
        if mode=="work":put(db,"inbox_enabled","1")
        job=secrets.token_hex(10)
        db.execute("INSERT INTO chat_refresh(id,started) VALUES(?,?)",(job,now()))
        if user_requested:put(db,"last_manual_refresh",job)
        db.execute("DELETE FROM chat_refresh WHERE id!=? AND rowid NOT IN (SELECT rowid FROM chat_refresh ORDER BY rowid DESC LIMIT 100)",(setting(db,"last_manual_refresh"),))
        if mode=="demo":
            for ch in ("whatsapp","messenger"):
                n=db.execute("SELECT count(DISTINCT thread) FROM messages WHERE channel=?",(ch,)).fetchone()[0]
                finish(db,job,ch,dict(state="done",checked=n,total=n,added=0,detail="Учебная история"))
        elif use_browser:
            from browser_inbox import make_plan,wake
            run=setting(db,"run_id") or "inbox"
            if make_plan(db,run,job,scheduled=scheduled):
                chat=setting(db,"search_chat")
                if chat:dispatch=(wake,(app,chat,run,job))
                else:
                    from browser_inbox import fail_plan
                    fail_plan(db,job,"Для панели не выбран чат встроенного браузера.")
        elif setting(db,"contact_transport")=="browser":
            result=dict(state="skipped",detail=MESSENGER_MANUAL)
            finish(db,job,"messenger",result)
        else:
            seen=setting(db,"extension_seen")
            if not seen or datetime.now(BALI)-datetime.fromisoformat(seen)>timedelta(minutes=3):
                finish(db,job,"messenger",dict(state="offline",detail="Расширение Яндекс Браузера не подключено. Открой «Подключения»."))
        result=summary(db,job)
    if dispatch:threading.Thread(target=dispatch[0],args=dispatch[1],daemon=True).start()
    if mode=="work" and not use_browser:threading.Thread(target=whatsapp_refresh,args=(app,job),daemon=True).start()
    return result

def plan(db):
    from service_limits import restriction
    if restriction(db,"messenger"):return {}
    put(db,"extension_seen",now())
    r=db.execute("SELECT * FROM chat_refresh ORDER BY rowid DESC LIMIT 1").fetchone()
    if not r or datetime.now(BALI)-datetime.fromisoformat(r["started"])>timedelta(minutes=5):return {}
    if r["claimed"] or (r["messenger"] and json.loads(r["messenger"]).get("state")!="offline"):return {}
    db.execute("UPDATE chat_refresh SET claimed=?,messenger='' WHERE id=?",(now(),r["id"]))
    listings={};threads=[]
    for x in db.execute("SELECT t.thread,t.villa,v.url FROM threads t JOIN villas v ON v.id=t.villa WHERE t.channel='messenger'"):
        if THREAD_URL.fullmatch(x["thread"]):threads.append(dict(thread=x["thread"],villa=x["villa"]))
        if x["url"]:listings[x["url"]]=x["villa"]
        if x["thread"].startswith("https://www.facebook.com/") and not THREAD_URL.fullmatch(x["thread"]):listings[x["thread"]]=x["villa"]
    known={x["thread"]:{"seller":x["seller"] or "", "title":x["title"] or ""} for x in db.execute("""
        SELECT DISTINCT m.thread,c.seller,c.title FROM messages m LEFT JOIN market_chats c ON c.url=m.thread
        WHERE m.channel='messenger'""") if x["thread"] in listings}
    for url,chat in known.items():
        chat["anchors"]=[m[0] for m in db.execute("""
            SELECT DISTINCT m.body FROM messages m WHERE m.channel='messenger' AND m.thread=?
            AND length(m.body) BETWEEN 28 AND 600 AND NOT EXISTS
            (SELECT 1 FROM messages other WHERE other.channel='messenger' AND other.thread!=m.thread AND other.body=m.body)
            ORDER BY m.stamp DESC LIMIT 5""",(url,))]
    return dict(id=r["id"],listings=listings,threads=threads,knownChats=known)
