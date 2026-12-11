"""Persistent start/stop control shared by the dashboard and background workers."""
import json
import secrets

from core import log, put, setting
import search_progress
import search_profile


def set_running(db, running):
    if running and setting(db, "paused") == "0" and setting(db, "run_id") and not search_progress.terminal(db):
        return
    if running:
        db.execute("UPDATE drafts SET state='superseded' WHERE state='login_wait'")
        run=secrets.token_hex(12)
        put(db, "run_id",run)
        profile=search_profile.criteria(db)
        put(db,"run_search_criteria",json.dumps(profile))
        search_progress.begin(db,run)
        put(db, "search_version", "2")
        put(db, "run_urls", "[]")
        put(db, "deadline", profile["move_in_by"])
        put(db, "paused", "0")
        log(db, "Прогон", "Начат новый прогон")
        return
    run_id=setting(db,"run_id")
    if run_id:
        from core import uid
        for row in db.execute("SELECT villa FROM search_cards WHERE review='contacted'").fetchall():
            key=uid("manual-reply",row["villa"],uid("availability",row["villa"],run_id))
            draft=db.execute("SELECT state FROM drafts WHERE id=? AND id NOT IN (SELECT id FROM browser_reply_dispatch)",(key,)).fetchone()
            if draft and draft["state"] in ("armed","queued","login_wait","expired","failed"):
                db.execute("""UPDATE search_cards SET review=CASE WHEN return_to_excluded=1 THEN 'excluded'
                    WHEN lease_term!='' THEN 'yearly' ELSE 'new' END,return_to_excluded=0 WHERE villa=?""",(row["villa"],))
    db.execute("UPDATE note_replies SET state='superseded' WHERE state='composing'")
    put(db, "paused", "1")
    put(db, "run_id", "")
    put(db, "delivery_until", "")
    db.execute("UPDATE drafts SET state='superseded' WHERE state IN ('armed','queued','login_wait') AND id NOT IN (SELECT id FROM browser_reply_dispatch)")
    db.execute("UPDATE drafts SET state='uncertain' WHERE state='inflight'")
    stopped = json.dumps({"state": "stopped", "detail": "Прогон остановлен пользователем"}, ensure_ascii=False)
    db.execute("UPDATE browser_inbox_plan SET result=? WHERE result=''",(stopped,))
    for channel in ("messenger", "whatsapp"):
        db.execute(f"UPDATE chat_refresh SET {channel}=? WHERE {channel}='' OR {channel} LIKE '%webFallback%'", (stopped,))
    log(db, "Прогон", "Остановлены поиск и отправка")

def batch_items(db,items):
    from core import clean_url
    seen=json.loads(setting(db,"run_urls","[]"))
    allowed=[]
    for item in items:
        url=clean_url(item.get("original_url") or item.get("url"))
        if not url:continue
        if url not in seen:
            if len(seen)+int(setting(db,"original_opens","0"))>=15:continue
            seen.append(url)
        allowed.append(item)
    put(db,"run_urls",json.dumps(seen))
    return allowed
