"""Local OCR and review-only parsing of WhatsApp screenshots."""
import json
from datetime import datetime
from pathlib import Path
import re
import subprocess
from core import BALI, bind, ingest, phone_key

CLOCK=re.compile(r"(?<!\d)([01]?\d|2[0-3]):([0-5]\d)(?:\s*(AM|PM))?\s*[✓✔√vV/›»\s]*$",re.I)
PHONE=re.compile(r"\+(?:\d[\s()-]*){7,15}\d")
SERVICE=re.compile(r"end.to.end encrypted|secure service from Meta|encrypted|unread messages?|непрочитан|this message was deleted|сообщение удалено|click to learn more|last seen|business account|бизнес.аккаунт",re.I)
DAY=re.compile(r"^(?:today|yesterday|сегодня|вчера|\d{1,2}[./]\d{1,2}[./]\d{2,4}|(?:mon|tues|wednes|thurs|fri|satur|sun)day)$",re.I)

def parse_lines(lines):
    lines=sorted(lines,key=lambda r:(r["y"]+r["h"]/2,r["x"]))
    phone=""
    for r in lines:
        if r["y"]<.18 and (m:=PHONE.search(r["text"])):
            phone=m[0].rstrip();break
    pending=[];messages=[];day_label=""
    def flush(time="",side=None):
        text=" ".join(r["text"] for r in pending).strip()
        if text and not SERVICE.search(text):
            x=min(r["x"] for r in pending)
            direction="in" if x<.16 else "out" if x>.29 or (side and side>.84) else "unknown"
            messages.append(dict(body=text,direction=direction,time=time,day_label=day_label))
        pending.clear()
    for r in lines:
        t=r["text"].strip()
        if not t:continue
        if DAY.fullmatch(t):
            flush();day_label=t;continue
        if r["y"]<.13 and phone and not day_label:continue
        if SERVICE.search(t) or t.lower() in ("online","в сети","to learn more."):continue
        m=CLOCK.search(t)
        if m:
            body=t[:m.start()].strip()
            if body:pending.append(dict(r,text=body))
            hr=int(m[1])
            if m[3]:hr=hr%12+(12 if m[3].lower()=="pm" else 0)
            flush(f"{hr:02}:{m[2]}",r["x"]+r["w"]);continue
        if pending and r["y"]-(pending[-1]["y"]+pending[-1]["h"])>max(.05,2.1*r["h"]):flush()
        pending.append(dict(r,text=t))
    flush()
    return dict(phone=phone,messages=messages)

def recognize(raw):
    binary=Path(__file__).resolve().parent/"mac"/"screenshot-text"
    if not binary.exists():raise ValueError("Распознавание на Mac ещё не собрано. Запустите mac/build.command.")
    result=subprocess.run([str(binary)],input=raw,capture_output=True,timeout=30)
    if result.returncode:raise ValueError("Не удалось прочитать изображение. Выберите PNG или JPEG с текстом переписки.")
    out=parse_lines(json.loads(result.stdout))
    if not out["messages"]:raise ValueError("На скриншоте не найден текст сообщений. Попробуйте снимок с открытым диалогом.")
    return out

def save_review(db,data):
    vid=data["villa"];villa=db.execute("SELECT phone,agent FROM villas WHERE id=?",(vid,)).fetchone()
    if not villa:raise ValueError("Выберите виллу для этих сообщений")
    thread=str(data.get("thread") or villa["phone"] or villa["agent"] or "").strip()
    if not thread:raise ValueError("Укажите контакт из заголовка чата")
    rows=data["messages"]
    if not isinstance(rows,list) or not 1<=len(rows)<=150:raise ValueError("Оставьте хотя бы одно сообщение")
    thread=bind(db,"whatsapp",thread,vid)
    imported=0
    for row in sorted(rows,key=lambda r:r["stamp"]):
        dt=datetime.fromisoformat(row["stamp"])
        if dt.tzinfo is None:raise ValueError("Укажите дату, время и часовой пояс")
        body=row["body"].strip()
        if not body:raise ValueError("Сообщение пустое")
        stamp=dt.astimezone(BALI).isoformat(timespec="seconds")
        same=db.execute("SELECT 1 FROM messages WHERE channel='whatsapp' AND thread=? AND substr(stamp,1,16)=? AND body=? AND direction=?",(thread,stamp[:16],body,row["direction"])).fetchone()
        if not same and ingest(db,dict(channel="whatsapp",thread=thread,villa=vid,direction=row["direction"],body=body,stamp=stamp)):imported+=1
    return {"count":imported,"duplicates":len(rows)-imported}
