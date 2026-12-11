"""Deliver one explicit availability inquiry from the panel in the existing desktop chat."""
import argparse
from datetime import datetime, timedelta
import json
from pathlib import Path
import secrets
import threading

from core import BALI, RENTED_STATUS, bind, connect, ingest, now, reconcile_manual_sends, setting, telegram_recipient, uid
from inbox import FACEBOOK_LISTING, PHONE, THREAD_URL, contacts, expire
from search_dispatch import notify
from search_profile import TELEGRAM_POST
from service_limits import BROWSER_GUIDANCE, restriction, restrict


# This is waiting time in the desktop chat, before any external send is allowed.
BROWSER_QUEUE_WINDOW = timedelta(hours=2)


def prior_inquiry(db,key,villa):
    return db.execute("""SELECT 1 FROM browser_outreach j JOIN drafts d USING(id)
        WHERE j.inquiry=1 AND d.id!=? AND d.villa=? AND d.state IN ('sent','inflight','uncertain','queued')""",
        (key,villa)).fetchone()


def wait_reason(db,channel):
    hold=restriction(db,channel)
    if hold:return hold,(datetime.now(BALI)+timedelta(minutes=5)).isoformat(timespec="seconds")
    return "",""


def postpone(db,key,reason,after):
    db.execute("UPDATE browser_reply_dispatch SET next_attempt=?,token='' WHERE id=?",(after,key))
    db.execute("UPDATE manual_replies SET error=? WHERE id=?",(reason,key))


def recover_outbox(db):
    """Restore only user-approved, unclaimed jobs with an open card and its original route."""
    reconcile_manual_sends(db)
    # Re-evaluate only unsent jobs deferred by the retired local daily cap.
    deferred=db.execute("""SELECT d.id,d.channel FROM drafts d JOIN manual_replies r USING(id)
        JOIN browser_reply_dispatch p USING(id) JOIN browser_outreach j USING(id)
        WHERE j.inquiry=1 AND d.state='queued' AND r.observed='' AND p.token=''
        AND r.error LIKE 'Лимит первых обращений за 24 часа.%'""").fetchall()
    for row in deferred:
        reason,after=wait_reason(db,row["channel"])
        postpone(db,row["id"],reason,after or now())
    rows=db.execute("""SELECT d.id,d.channel,d.thread,d.villa,j.inquiry FROM browser_outreach j
        JOIN drafts d USING(id) JOIN manual_replies r USING(id) JOIN villas v ON v.id=d.villa
        JOIN search_cards c ON c.villa=d.villa LEFT JOIN browser_reply_dispatch p USING(id)
        WHERE d.state IN ('expired','queued') AND r.observed='' AND p.id IS NULL AND v.closed=0
        AND (j.inquiry=1 AND c.review='contacted' OR j.inquiry=0 AND d.purpose='Ответ из карточки' AND c.review!='rejected')
        AND NOT EXISTS (SELECT 1 FROM messages m WHERE m.villa=d.villa AND m.channel=d.channel AND m.thread=d.thread
            AND m.stamp>d.stamp AND d.state='expired')
        AND NOT EXISTS (SELECT 1 FROM drafts newer JOIN browser_outreach other ON other.id=newer.id
            WHERE newer.villa=d.villa AND newer.channel=d.channel AND newer.thread=d.thread AND newer.rowid>d.rowid
            AND d.state='expired' AND newer.state!='superseded')
        ORDER BY d.stamp,d.rowid""").fetchall()
    for row in rows:
        key=row["id"]
        if {"channel":row["channel"],"thread":row["thread"]} not in contacts(db,row["villa"]):continue
        if row["inquiry"] and prior_inquiry(db,key,row["villa"]):continue
        reason,after=wait_reason(db,row["channel"])
        db.execute("INSERT INTO browser_reply_dispatch(id,next_attempt) VALUES(?,?)",(key,after or now()))
        db.execute("UPDATE drafts SET state='queued' WHERE id=?",(key,))
        db.execute("UPDATE manual_replies SET expires='',error=? WHERE id=?",(reason,key))
    # Accepted by an older CLI without an acknowledgement from the browser.
    db.execute("""UPDATE browser_reply_dispatch SET next_attempt=? WHERE next_attempt=''
        AND id IN (SELECT id FROM drafts WHERE state='queued')""",(now(),))


def selected(db, run, key, *, previous_reply=False):
    row = db.execute("""SELECT d.*,v.title,v.url,v.phone,v.closed,v.next_step,c.review,r.observed,r.expires,r.error,j.run AS job_run,j.inquiry,
        EXISTS(SELECT 1 FROM browser_reply_dispatch p WHERE p.id=d.id) AS durable_reply
        FROM drafts d JOIN manual_replies r USING(id) JOIN villas v ON v.id=d.villa
        LEFT JOIN search_cards c ON c.villa=v.id LEFT JOIN browser_outreach j ON j.id=d.id WHERE d.id=?""", (key,)).fetchone()
    older_reply=previous_reply and row and row["inquiry"]==0 and row["purpose"]=="Ответ из карточки"
    if not row or (row["job_run"] != run and not older_reply and uid("manual-reply", row["villa"], uid("availability", row["villa"], run)) != key):
        raise ValueError("Запрос для этого прогона не найден")
    return row


def active(db, run, row):
    decline=row["purpose"]=="Отказ от замены"
    return ((setting(db,"run_id") == run or row["durable_reply"]) and setting(db, "paused") == "0"
            and (row["review"] == "contacted" if row["inquiry"]!=0 else row["review"]!="rejected" or (decline and row["next_step"]==RENTED_STATUS))
            and (not row["closed"] or decline))


def enqueue(app, db, key, inquiry=True, retry=False):
    run, chat = setting(db, "run_id"), setting(db, "search_chat")
    if not chat:
        raise ValueError("Чат панели не подключён")
    row=db.execute("SELECT d.state,d.purpose,d.villa,d.channel,d.thread,r.observed FROM drafts d JOIN manual_replies r USING(id) WHERE d.id=?",(key,)).fetchone()
    allowed=("armed","failed","expired","login_wait") if retry else ("armed",)
    if not row or row["observed"] or row["state"] not in allowed:
        return {"id":key,"state":row["state"] if row else None}
    durable=inquiry or row["purpose"]=="Ответ из карточки"
    if inquiry and prior_inquiry(db,key,row["villa"]):raise ValueError("По этой вилле уже есть первичный запрос")
    reason,after=wait_reason(db,row["channel"])
    if reason and not durable:raise ValueError(reason)
    changed=db.execute("UPDATE drafts SET state='queued' WHERE id=? AND state=?",(key,row["state"])).rowcount
    if not changed:return {"id":key,"state":"queued"}
    db.execute("INSERT OR REPLACE INTO browser_outreach(id,run,inquiry) VALUES(?,?,?)",(key,run,int(inquiry)))
    expires="" if durable else (datetime.now(BALI)+BROWSER_QUEUE_WINDOW).isoformat()
    db.execute("UPDATE manual_replies SET expires=?,error=? WHERE id=?",(expires,reason,key))
    if durable:
        db.execute("INSERT INTO browser_reply_dispatch(id,next_attempt) VALUES(?,?)",(key,after or now()))
    # Commit before another process can receive the instruction.
    db.commit()
    if inquiry:app.outbox_ready.set()
    elif not after:
        threading.Thread(target=wake, args=(app, run, chat, key), daemon=True).start()
    return {"id": key, "state": "queued"}


def retry(app, db, vid, key, *, manual_reply=False):
    run = setting(db, "run_id")
    row = selected(db, run, key, previous_reply=manual_reply)
    if row["villa"] != vid or not active(db, run, row):
        raise ValueError("Выбор виллы изменился")
    if manual_reply and (row["inquiry"]!=0 or row["purpose"]!="Ответ из карточки"):
        raise ValueError("Выберите ответ из этой переписки")
    if row["observed"] or row["state"] not in ("failed","expired"):
        return {"id": key, "state": row["state"]}
    if manual_reply and {"channel":row["channel"],"thread":row["thread"]} not in contacts(db,vid):
        raise ValueError("Этот диалог больше не привязан к вилле")
    return enqueue(app, db, key, inquiry=row["inquiry"]!=0,retry=True)


def cancel_reply(db, vid, key):
    updated=db.execute("""UPDATE drafts SET state='superseded' WHERE id=? AND villa=? AND state='queued'
        AND id IN (SELECT p.id FROM browser_reply_dispatch p JOIN browser_outreach j USING(id) WHERE j.inquiry=0)""",(key,vid)).rowcount
    if not updated:raise ValueError("Отправка уже началась или была остановлена. Проверьте переписку.")
    db.execute("UPDATE manual_replies SET error='' WHERE id=?",(key,))
    return {"id":key,"state":"superseded"}


def wake_pending(app):
    with app.db("work") as db:
        if setting(db,"paused")=="1":return
        chat=setting(db,"search_chat")
        row=db.execute("""SELECT j.run,j.id FROM browser_reply_dispatch p JOIN browser_outreach j USING(id)
            JOIN drafts d USING(id) JOIN villas v ON v.id=d.villa LEFT JOIN search_cards c ON c.villa=v.id
            WHERE d.state='queued' AND v.closed=0 AND coalesce(c.review,'')!='rejected'
            AND (j.inquiry=0 OR c.review='contacted') AND p.next_attempt!='' AND p.next_attempt<=?
            AND (j.inquiry=0 OR NOT EXISTS (SELECT 1 FROM browser_reply_dispatch busy
                JOIN browser_outreach b USING(id) JOIN drafts other USING(id)
                WHERE b.inquiry=1 AND other.state='queued' AND busy.id!=p.id AND busy.token!='' AND busy.next_attempt>?))
            ORDER BY p.next_attempt,d.rowid LIMIT 1""",(now(),now())).fetchone()
    if chat and row:wake(app,row["run"],chat,row["id"])


def wake(app, run, chat, key):
    token=secrets.token_hex(12)
    with app.db("work") as db:
        db.execute("BEGIN IMMEDIATE")
        try:row=selected(db,run,key)
        except ValueError:return
        if row["state"]!="queued" or not active(db,run,row):return
        if row["durable_reply"]:
            reason,after=wait_reason(db,row["channel"])
            if reason:
                postpone(db,key,reason,after)
                return
            taken=db.execute("""UPDATE browser_reply_dispatch SET next_attempt=?,token=? WHERE id=?
                AND next_attempt!='' AND next_attempt<=?""",
                ((datetime.now(BALI)+timedelta(seconds=90)).isoformat(timespec="seconds"),token,key,now())).rowcount
            if not taken:return
    command = f"python3 -B outreach.py {run} {key}"
    author_lookup=row["inquiry"]==1 and row["channel"]=="telegram" and row["thread"]==row["url"] and TELEGRAM_POST.fullmatch(row["url"])
    route_rule=(f"Открой указанный пост {row['url']} в Telegram Web. Из этого сообщения открой профиль человека, который разместил объявление, "
                "либо явно указанного им автора при публикации от имени канала. Сверь объявление и личный профиль. Открой личный чат. "
                "Проверь историю на тот же запрос. Не пиши в группу, канал или боту. Если личный автор не определяется, запиши blocked с причиной. "
                f"При claim передай --channel telegram --thread ЛИЧНАЯ_ССЫЛКА --author-post {row['url']}. "
                "Допустима публичная ссылка профиля или видимая ссылка Telegram Web на личный диалог с положительным числовым ID. "
                if author_lookup else "Используй только личный профиль автора в Telegram Web, указанный в задании. "
                if row["channel"]=="telegram" else "Для первого запроса используй WhatsApp Web по номеру из карточки или оригинала, без номера — личный Messenger автора. ")
    prompt = (f"Панель вилл. Отправка в одном выбранном диалоге только во встроенном браузере, в фоне. В villa-pipeline выполни {command} status. "
              "Если active не true или state не queued, ничего не отправляй. Используй только указанный оригинал и личный чат автора. "
              + route_rule + "Для ответа в уже привязанном чате сохрани его канал и адресата. При необходимости привязки WhatsApp Web запроси вход в этом браузере. Приложения Mac не открывай. "
              "Если уже выбран канал telegram, используй Telegram Web только для личного диалога указанного автора. Перед отправкой сверь профиль. Не пиши в канал, группу или отдельному боту. "
              "В WhatsApp отвечай в уже привязанном чате подтверждённого бизнес-номера продавца, если история явно относится к этой вилле. "
              "Автоматический ответ помощника в таком чате сам по себе не требует передачи разговора человеку. Если продавец или связь номера с виллой не подтверждены, остановись. "
              "Если в Messenger привязан оригинал объявления Marketplace или пост группы Facebook, открой из объявления только личный чат продавца. "
              "Сверь профиль продавца, участников и прежнее исходящее по этому объявлению. При claim передай привязанный URL объявления. "
              "Проверь историю только этого чата на тот же запрос. При блокировке до отправки запиши blocked с причиной. "
              + BROWSER_GUIDANCE +
              f"Если до claim сайт временно не загрузился или пропала связь, выполни {command} defer --reason с причиной. "
              f"Непосредственно перед отправкой выполни {command} claim --channel whatsapp|messenger|telegram --thread НОМЕР_ИЛИ_ССЫЛКА_ДИАЛОГА. "
              "Только если claimed=true, отправь выданный body дословно одному адресату, сохрани язык, абзацы и пунктуацию. Если запрос уже отправлен, привяжи видимое исходящее без повтора. "
              f"После подтверждённого исходящего выполни {command} sent. При неясном результате не повторяй. "
              "Для blocked передай --reason с конкретной причиной. Сообщи результат. Поиск жилья не запускай.")
    result = notify(chat, prompt)
    if row["durable_reply"]:
        retry_at=(datetime.now(BALI)+timedelta(minutes={"failed":1,"unconfirmed":10,"queued":30}[result])).isoformat(timespec="seconds")
        detail={"queued":"Передано в очередь чата Codex.",
                "unconfirmed":"Запрос в очереди. Ожидаем подключения чата Codex.",
                "failed":"Связь с чатом Codex прервалась. Панель повторит передачу задания."}[result]
        with app.db("work") as db:
            changed=db.execute("UPDATE browser_reply_dispatch SET next_attempt=?,token=? WHERE id=? AND token=?",
                               (retry_at,"" if result=="failed" else "handed",key,token)).rowcount
            if changed:
                db.execute("""UPDATE manual_replies SET error=? WHERE id=? AND EXISTS
                    (SELECT 1 FROM drafts WHERE id=? AND state='queued')""",(detail,key,key))
    elif result == "unconfirmed":
        # The CLI accepted the prompt, but could not confirm resuming the chat.
        # It may still run later. Keep the original job eligible for one claim.
        with app.db("work") as db:
            db.execute("""UPDATE manual_replies SET error=? WHERE id=? AND EXISTS
                (SELECT 1 FROM drafts WHERE id=? AND state='queued')""",
                ("Запрос в очереди. Ожидаем подключения чата панели.",key,key))
    elif result != "queued":
        with app.db("work") as db:
            if db.execute("UPDATE drafts SET state='failed' WHERE id=? AND state='queued'", (key,)).rowcount:
                db.execute("UPDATE manual_replies SET error=? WHERE id=?",
                           ("Не удалось передать запрос в чат панели", key))


def execute(db, run, key, action, channel="", thread="", reason="",restricted=False,until="",author_post=""):
    db.execute("BEGIN IMMEDIATE")
    if action in ("status", "claim"):
        expire(db)
    row = selected(db, run, key)
    is_active = active(db, run, row)
    if action == "status":
        if row["durable_reply"] and row["state"]=="queued":
            reason,after=wait_reason(db,row["channel"])
            if reason:
                postpone(db,key,reason,after)
                return {**dict(row),"active":False,"reason":reason,"resume_at":after}
        hold=restriction(db,row["channel"])
        if hold and row["state"]=="queued":
            db.execute("UPDATE drafts SET state='failed' WHERE id=?",(key,))
            db.execute("UPDATE manual_replies SET error=? WHERE id=?",(hold,key))
            return {"active":False,"state":"failed","reason":hold}
        return {**dict(row), "active": is_active}
    if action == "sent":
        if row["state"] == "sent":
            return {"sent": True}
        if row["state"] not in ("inflight", "uncertain"):
            raise ValueError("Нет отправки для проверки")
        # A receipt remains valid even if the user stopped the run after the press.
        stamp = now()
        db.execute("UPDATE manual_replies SET expires=? WHERE id=?", (stamp, key))
        ingest(db, dict(channel=row["channel"], thread=row["thread"], villa=row["villa"],
                        external_id="panel-observed:"+key, direction="out", body=row["body"], stamp=stamp), history=True)
        if db.execute("SELECT state FROM drafts WHERE id=?", (key,)).fetchone()[0] != "sent":
            raise ValueError("Не удалось привязать исходящее к запросу")
        return {"sent": True}
    if action=="defer":
        if not reason.strip():raise ValueError("Укажите причину ожидания")
        if row["state"]=="queued" and row["durable_reply"] and is_active:
            after=(datetime.now(BALI)+timedelta(minutes=10)).isoformat(timespec="seconds")
            postpone(db,key,reason.strip()[:400],after)
            return {"state":"queued","resume_at":after}
        if row["state"]=="queued" and is_active:action="blocked"
        else:return {"state":row["state"]}
    if action == "blocked":
        if not reason.strip():
            raise ValueError("Укажите причину")
        if row["state"] == "queued":
            if restricted:
                restrict(db,channel or row["channel"],reason,until)
                if row["durable_reply"]:
                    postpone(db,key,*wait_reason(db,channel or row["channel"]))
                    return {"state":"queued","reason":reason}
            db.execute("UPDATE drafts SET state='failed' WHERE id=?", (key,))
            db.execute("UPDATE manual_replies SET error=? WHERE id=?", (reason.strip()[:400], key))
        return {"state": db.execute("SELECT state FROM drafts WHERE id=?", (key,)).fetchone()[0]}
    if not is_active or row["state"] != "queued" or row["observed"]:
        return {"claimed": False}
    verified_post=(row["inquiry"]==1 and row["channel"]=="messenger" and not row["phone"] and thread==row["url"] and thread==row["thread"] and thread.startswith("https://www.facebook.com/"))
    listing_reply=(row["inquiry"]==0 and channel==row["channel"]=="messenger" and thread==row["thread"]==row["url"]
        and FACEBOOK_LISTING.fullmatch(thread) and db.execute("""SELECT 1 FROM messages m
            JOIN threads t ON t.villa=m.villa AND t.channel=m.channel AND t.thread=m.thread
            WHERE m.villa=? AND m.channel='messenger' AND m.thread=? AND m.direction='out' AND instr(m.body,?)>0 LIMIT 1""",
            (row["villa"],thread,thread)).fetchone())
    telegram_lookup=(row["inquiry"]==1 and row["channel"]=="telegram" and row["thread"]==row["url"]
                     and TELEGRAM_POST.fullmatch(row["url"]))
    if telegram_lookup:
        personal=telegram_recipient(thread)
        source="https://t.me/"+telegram_lookup[1].lower()
        if (channel!="telegram" or author_post!=row["url"] or not personal or personal.lower()==source
                or db.execute("SELECT 1 FROM sources WHERE lower(rtrim(url,'/'))=lower(?)",(personal,)).fetchone()):
            raise ValueError("Откройте личный профиль автора из конкретной публикации Telegram")
        thread=personal
    if not ((channel == "whatsapp" and PHONE.fullmatch(thread)) or
            (channel=="telegram" and row["channel"]=="telegram" and (telegram_lookup or telegram_recipient(thread)==row["thread"])) or
            (channel == "messenger" and (THREAD_URL.fullmatch(thread) or verified_post or listing_reply))):
        raise ValueError("Нужен проверенный личный диалог автора")
    if row["channel"] in ("whatsapp","telegram") and not telegram_lookup and (channel!=row["channel"] or thread!=row["thread"]):
        raise ValueError("Канал или номер не совпадает с выбранной карточкой")
    if row["inquiry"]==0 and (channel,thread)!=(row["channel"],row["thread"]):
        raise ValueError("Для ответа нужен исходный диалог")
    limit,after=wait_reason(db,channel)
    if limit and row["durable_reply"]:
        if telegram_lookup:
            bind(db,channel,thread,row["villa"])
            db.execute("UPDATE drafts SET thread=? WHERE id=?",(thread,key))
        postpone(db,key,limit,after)
        return {"claimed":False,"reason":limit,"resume_at":after}
    if row["inquiry"] and prior_inquiry(db,key,row["villa"]):
        limit="По этой вилле уже есть первичный запрос. Проверьте переписку."
    if limit:
        db.execute("UPDATE drafts SET state='failed' WHERE id=?",(key,))
        db.execute("UPDATE manual_replies SET error=? WHERE id=?",(limit,key))
        return {"claimed":False,"reason":limit}
    if db.execute("SELECT 1 FROM drafts WHERE id<>? AND channel=? AND thread=? AND state IN ('inflight','uncertain')",
                  (key, channel, thread)).fetchone():
        raise ValueError("Для этого адресата уже проверяется отправка")
    bind(db, channel, thread, row["villa"])
    db.execute("UPDATE drafts SET channel=?,thread=?,state='inflight',stamp=? WHERE id=?", (channel,thread,now(),key))
    db.execute("UPDATE manual_replies SET expires=?,error='' WHERE id=?",
               ((datetime.now(BALI)+timedelta(minutes=5)).isoformat(),key))
    return {"claimed": True, "body": row["body"]}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run")
    parser.add_argument("key")
    parser.add_argument("action", choices=("status","claim","sent","blocked","defer"))
    parser.add_argument("--channel", default="")
    parser.add_argument("--thread", default="")
    parser.add_argument("--author-post",default="")
    parser.add_argument("--reason", default="")
    parser.add_argument("--restricted",action="store_true")
    parser.add_argument("--until",default="")
    args = parser.parse_args()
    with connect(Path(__file__).resolve().parent/"var/work.sqlite") as db:
        print(json.dumps(execute(db, **vars(args)), ensure_ascii=False))
