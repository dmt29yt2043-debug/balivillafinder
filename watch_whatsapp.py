"""Read registered villa chats in the signed-in Mac session when the panel requests a refresh."""
import fcntl
import time
from datetime import datetime, timedelta
from app import App, BASE
from core import BALI, now, put
from refresh import read_whatsapp, summary


def main():
    app=App(BASE/"var")
    with (app.root/"whatsapp-reader.lock").open("a") as lock:
        try:
            fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except BlockingIOError:
            return
        last_job=None
        while True:
            with app.db("work") as db:
                job=summary(db)
            if (job and job["id"]!=last_job and job["whatsapp"].get("webFallback")
                    and datetime.now(BALI)-datetime.fromisoformat(job["started"])<timedelta(minutes=5)):
                last_job=job["id"]
                try:
                    read_whatsapp(app,last_job)
                except (OSError,ValueError,RuntimeError) as exc:
                    with app.db("work") as db:
                        put(db,"health:WhatsApp на Mac",now()+" · "+str(exc)[:160])
                except Exception as exc:
                    print("WhatsApp reader:",type(exc).__name__,flush=True)
            time.sleep(5)

if __name__=="__main__":
    main()
