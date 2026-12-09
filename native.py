"""Read visible allowlisted WhatsApp conversations through the macOS AX helper."""
import json
import re
import subprocess
from datetime import datetime, timedelta
from pathlib import Path

from core import BALI, ingest, now, put, setting

def unpack(label,phone,base):
    direction="out" if re.search(r"^(?:your message|ваше сообщение)|\bsent to\b",label,re.I) else "in" if re.search(r"^(?:message from|сообщение от)|\breceived from\b",label,re.I) else "unknown"
    match=re.search(r"\b(today|yesterday|сегодня|вчера|\d{4}-\d{2}-\d{2})[,\s]*(?:at |в )?(\d{1,2}):(\d{2})\s*(am|pm)?",label,re.I)
    if not match:return None
    y=match[1].lower()
    if y in ("today","сегодня"):day=base.date()
    elif y in ("yesterday","вчера"):day=base.date()-timedelta(days=1)
    else:day=datetime.fromisoformat(y).date()
    h=int(match[2]);mer=(match[4] or "").lower();h=h%12+(12 if mer=="pm" else 0) if mer else h
    stamp=datetime(day.year,day.month,day.day,h,int(match[3]),tzinfo=base.tzinfo)
    body=(label[:match.start()]+" "+label[match.end():]).strip(" ,.:\n")
    body=re.sub(r"^(?:Your message|Ваше сообщение|Message from [^:]+):\s*","",body,flags=re.I)
    if not body:return None
    return dict(channel="whatsapp",thread=phone,stamp=stamp.isoformat(),direction=direction,body=body)

def collect(db):
    folder=Path(__file__).resolve().parent
    binary=folder/"mac"/"whatsapp-reader"
    if not binary.is_file():raise ValueError("Сначала соберите помощник mac/build.command")
    phones=[r[0] for r in db.execute("SELECT DISTINCT thread FROM threads WHERE channel='whatsapp' AND thread GLOB '62[0-9]*' ORDER BY thread")]
    if not phones:return
    params={"phones":phones}
    if setting(db,"wa_rotate")=="1":
        i=int(setting(db,"wa_index","0"))%len(phones);params["rotate"]=phones[i];put(db,"wa_index",i+1)
    r=subprocess.run([str(binary)],input=json.dumps(params),text=True,capture_output=True,timeout=18)
    if r.returncode:raise ValueError("Помощник WhatsApp завершился с ошибкой")
    d=json.loads(r.stdout)
    if d.get("error"):raise ValueError(d["error"])
    count=0;skipped=0
    local_time=datetime.now().astimezone()
    for row in d.get("rows",[]):
        m=unpack(row["label"],d["phone"],local_time)
        if m:ingest(db,m);count+=1
        else:skipped+=1
    put(db,"health:whatsapp",now()+" · "+d.get("status","")+" · с датой: "+str(count)+", пропущено: "+str(skipped))

