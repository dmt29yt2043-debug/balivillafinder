"""Send one user-authored reply via the local WhatsApp app and verify the archive receipt."""
import json
import subprocess
import threading
import time
from urllib.parse import urlencode
from datetime import datetime, timedelta
from pathlib import Path
from core import BALI, ingest, now, setting
from inbox import WA_FOLDER, archive_read, readonly

_native_lock = threading.Lock()
_process_lock = threading.Lock()
_active_process = None
HELPER = Path(__file__).resolve().parent/"mac"/"whatsapp-sender"


def stop_pending():
    with _process_lock:
        if _active_process is not None and _active_process.poll() is None:
            _active_process.terminate()


def unique_name(phone):
    try:
        with readonly(WA_FOLDER/"ChatStorage.sqlite") as db:
            jid=phone+"@s.whatsapp.net"
            row=db.execute("SELECT ZPARTNERNAME FROM ZWACHATSESSION WHERE ZGROUPINFO IS NULL AND (ZCONTACTJID=? OR ZCONTACTIDENTIFIER=?)",(jid,jid)).fetchone()
            if row and row[0] and db.execute("SELECT count(*) FROM ZWACHATSESSION WHERE ZPARTNERNAME=?",(row[0],)).fetchone()[0]==1:return row[0]
    except Exception:pass
    return ""

def dispatch(app,key):
    from service_limits import restriction
    global _active_process
    with _native_lock:
        with app.db("work") as db:
            db.execute("BEGIN IMMEDIATE")
            if setting(db,"contact_transport")=="browser" or setting(db,"paused")=="1":return
            row=db.execute("""SELECT d.*,r.expires FROM drafts d JOIN manual_replies r ON d.id=r.id
                   WHERE d.id=? AND d.channel='whatsapp' AND d.state='armed' AND r.expires>?""",(key,now())).fetchone()
            if not row:return
            held=restriction(db,"whatsapp")
            if held:
                db.execute("UPDATE drafts SET state='failed' WHERE id=?",(key,))
                db.execute("UPDATE manual_replies SET error=? WHERE id=?",(held,key))
                return
            phone=row["thread"]
            if db.execute("SELECT 1 FROM drafts WHERE channel='whatsapp' AND thread=? AND state IN ('inflight','uncertain')",(phone,)).fetchone():return
            db.execute("UPDATE drafts SET state='inflight' WHERE id=?",(key,))
        started=datetime.now(BALI)-timedelta(seconds=1)
        try:
            payload=json.dumps(dict(phone=phone,body=row["body"],name=unique_name(phone)))
            with app.db("work") as db, _process_lock:
                state=db.execute("SELECT state FROM drafts WHERE id=?",(key,)).fetchone()
                if setting(db,"contact_transport")=="browser" or setting(db,"paused")=="1" or not state or state[0]!="inflight":return
                if restriction(db,"whatsapp"):
                    db.execute("UPDATE drafts SET state='failed' WHERE id=?",(key,))
                    db.execute("UPDATE manual_replies SET error=? WHERE id=?",(restriction(db,"whatsapp"),key))
                    return
                process=subprocess.Popen([str(HELPER)],stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True)
                _active_process=process
            try:
                output,_=process.communicate(payload,timeout=35)
                result=json.loads(output) if process.returncode==0 else {"attempted":True}
            except subprocess.TimeoutExpired:
                process.kill()
                process.communicate()
                result={"attempted":True}
            finally:
                with _process_lock:_active_process=None
        except FileNotFoundError:result={"error":"Помощник WhatsApp недоступен"}
        except Exception:result={"attempted":True}
        if result.get("attempted"):
            for i in range(12):
                try:
                    batches,_=archive_read([phone],started)
                    receipt=next((m for m in batches.get(phone,[]) if m["direction"]=="out" and m["body"]==row["body"]),None)
                    if receipt:
                        with app.db("work") as db:ingest(db,dict(receipt,villa=row["villa"]),history=True)
                        return
                except Exception:pass
                time.sleep(.6)
        with app.db("work") as db:
            state="uncertain" if result.get("attempted") else "failed"
            # A recently connected browser can take over only if no press was attempted.
            seen=setting(db,"extension_seen")
            if state=="failed" and setting(db,"paused")!="1" and seen and datetime.now(BALI)-datetime.fromisoformat(seen)<timedelta(minutes=2):state="armed"
            db.execute("UPDATE drafts SET state=? WHERE id=? AND state='inflight'",(state,key))
            db.execute("UPDATE manual_replies SET error=? WHERE id=? AND observed=''",(result.get("error","Откройте чат и проверьте последнее исходящее сообщение."),key))

def open_draft(db,vid,phone,body):
    from inbox import contacts,PHONE
    if not PHONE.fullmatch(phone) or {"channel":"whatsapp","thread":phone} not in contacts(db,vid):
        raise ValueError("Номер не привязан к вилле")
    if not isinstance(body,str) or not body.strip() or len(body)>4000:raise ValueError("Введите текст ответа")
    subprocess.run(["/usr/bin/open","-a","WhatsApp","whatsapp://send?"+urlencode({"phone":phone,"text":body})],check=True,timeout=8)
    return {"opened":True}
