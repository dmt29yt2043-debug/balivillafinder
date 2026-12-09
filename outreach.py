"""Deliver one explicit availability inquiry from the panel in the existing desktop chat."""
import argparse
from datetime import datetime, timedelta
import json
from pathlib import Path
import threading

from core import BALI, RENTED_STATUS, bind, connect, ingest, now, setting, telegram_recipient, uid
from inbox import PHONE, THREAD_URL
from search_dispatch import notify


def selected(db, run, key):
    row = db.execute("""SELECT d.*,v.title,v.url,v.phone,v.closed,v.next_step,c.review,r.observed,j.run AS job_run,j.inquiry
        FROM drafts d JOIN manual_replies r USING(id) JOIN villas v ON v.id=d.villa
        LEFT JOIN search_cards c ON c.villa=v.id LEFT JOIN browser_outreach j ON j.id=d.id WHERE d.id=?""", (key,)).fetchone()
    if not row or (row["job_run"] != run and uid("manual-reply", row["villa"], uid("availability", row["villa"], run)) != key):
        raise ValueError("Запрос для этого прогона не найден")
    return row


def active(db, run, row):
    decline=row["purpose"]=="Отказ от замены"
    return (setting(db, "run_id") == run and setting(db, "paused") == "0"
            and (row["review"] == "contacted" if row["inquiry"]!=0 else row["review"]!="rejected" or (decline and row["next_step"]==RENTED_STATUS))
            and (not row["closed"] or decline))


def enqueue(app, db, key, inquiry=True, retry=False):
    run, chat = setting(db, "run_id"), setting(db, "search_chat")
    if not chat:
        raise ValueError("Чат панели не подключён")
    row=db.execute("SELECT d.state,r.observed FROM drafts d JOIN manual_replies r USING(id) WHERE d.id=?",(key,)).fetchone()
    allowed=("armed","failed","expired","login_wait") if retry else ("armed",)
    if not row or row["observed"] or row["state"] not in allowed:
        return {"id":key,"state":row["state"] if row else None}
    changed=db.execute("UPDATE drafts SET state='queued' WHERE id=? AND state=?",(key,row["state"])).rowcount
    if not changed:return {"id":key,"state":"queued"}
    db.execute("INSERT OR REPLACE INTO browser_outreach(id,run,inquiry) VALUES(?,?,?)",(key,run,int(inquiry)))
    db.execute("UPDATE manual_replies SET expires=?,error='' WHERE id=?",
               ((datetime.now(BALI)+timedelta(minutes=30)).isoformat(), key))
    # Commit before another process can receive the instruction.
    db.commit()
    threading.Thread(target=wake, args=(app, run, chat, key), daemon=True).start()
    return {"id": key, "state": "queued"}


def retry(app, db, vid, key):
    run = setting(db, "run_id")
    row = selected(db, run, key)
    if row["villa"] != vid or not active(db, run, row):
        raise ValueError("Выбор виллы изменился")
    if row["observed"] or row["state"] not in ("failed", "expired"):
        return {"id": key, "state": row["state"]}
    return enqueue(app, db, key, retry=True)


def wake(app, run, chat, key):
    command = f"python3 -B outreach.py {run} {key}"
    prompt = (f"Панель вилл. Отправка в одном выбранном диалоге только во встроенном браузере, в фоне. В villa-pipeline выполни {command} status. "
              "Если active не true или state не queued, ничего не отправляй. Используй только указанный оригинал и личный чат автора. "
              "Для первого запроса используй WhatsApp Web по номеру из карточки или оригинала, без номера — личный Messenger автора. Для ответа в уже привязанном чате сохрани его канал и адресата. При необходимости привязки WhatsApp Web запроси вход в этом браузере. Приложения Mac не открывай. "
              "Если уже выбран канал telegram, используй Telegram Web только для личного диалога указанного автора. Перед отправкой сверь профиль, не пиши в канал, группу или боту. "
              "Проверь историю только этого чата на тот же запрос. При блокировке до отправки запиши blocked с причиной. "
              f"Непосредственно перед отправкой выполни {command} claim --channel whatsapp|messenger|telegram --thread НОМЕР_ИЛИ_ССЫЛКА_ДИАЛОГА. "
              "Только если claimed=true, отправь выданный body одному адресату. Если запрос уже отправлен, привяжи видимое исходящее без повтора. "
              f"После подтверждённого исходящего выполни {command} sent. При неясном результате не повторяй. "
              "Для blocked передай --reason с конкретной причиной. Сообщи результат. Поиск жилья не запускай.")
    result = notify(chat, prompt)
    if result != "queued":
        with app.db("work") as db:
            if db.execute("UPDATE drafts SET state='failed' WHERE id=? AND state='queued'", (key,)).rowcount:
                db.execute("UPDATE manual_replies SET error=? WHERE id=?",
                           ("Не удалось передать запрос в чат панели", key))


def execute(db, run, key, action, channel="", thread="", reason=""):
    db.execute("BEGIN IMMEDIATE")
    row = selected(db, run, key)
    is_active = active(db, run, row)
    if action == "status":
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
    if action == "blocked":
        if not reason.strip():
            raise ValueError("Укажите причину")
        if row["state"] == "queued":
            db.execute("UPDATE drafts SET state='failed' WHERE id=?", (key,))
            db.execute("UPDATE manual_replies SET error=? WHERE id=?", (reason.strip()[:400], key))
        return {"state": db.execute("SELECT state FROM drafts WHERE id=?", (key,)).fetchone()[0]}
    if not is_active or row["state"] != "queued" or row["observed"]:
        return {"claimed": False}
    verified_post=(row["inquiry"]==1 and row["channel"]=="messenger" and not row["phone"] and thread==row["url"] and thread==row["thread"] and thread.startswith("https://www.facebook.com/"))
    if not ((channel == "whatsapp" and PHONE.fullmatch(thread)) or
            (channel=="telegram" and row["channel"]=="telegram" and telegram_recipient(thread)==row["thread"]) or
            (channel == "messenger" and (THREAD_URL.fullmatch(thread) or verified_post))):
        raise ValueError("Нужен проверенный личный диалог автора")
    if row["channel"] in ("whatsapp","telegram") and (channel!=row["channel"] or thread!=row["thread"]):
        raise ValueError("Канал или номер не совпадает с выбранной карточкой")
    if row["inquiry"]==0 and (channel,thread)!=(row["channel"],row["thread"]):
        raise ValueError("Для ответа нужен исходный диалог")
    if db.execute("SELECT 1 FROM drafts WHERE id<>? AND channel=? AND thread=? AND state IN ('inflight','uncertain')",
                  (key, channel, thread)).fetchone():
        raise ValueError("Для этого адресата уже проверяется отправка")
    bind(db, channel, thread, row["villa"])
    db.execute("UPDATE drafts SET channel=?,thread=?,state='inflight',stamp=? WHERE id=?", (channel,thread,now(),key))
    db.execute("UPDATE manual_replies SET expires=? WHERE id=?",
               ((datetime.now(BALI)+timedelta(minutes=5)).isoformat(),key))
    return {"claimed": True, "body": row["body"]}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run")
    parser.add_argument("key")
    parser.add_argument("action", choices=("status","claim","sent","blocked"))
    parser.add_argument("--channel", default="")
    parser.add_argument("--thread", default="")
    parser.add_argument("--reason", default="")
    args = parser.parse_args()
    with connect(Path(__file__).resolve().parent/"var/work.sqlite") as db:
        print(json.dumps(execute(db, **vars(args)), ensure_ascii=False))
