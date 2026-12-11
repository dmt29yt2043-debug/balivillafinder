"""Cache only public HitHouse property images already selected in the current run."""
from concurrent.futures import ThreadPoolExecutor
from http.client import HTTPSConnection
from pathlib import Path
import re
import ssl
import subprocess
import tempfile
import threading

from core import setting
from gallery import image_type

PATH=re.compile(r"https://hithouse\.app(/media/([0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12})/\d+(?:\.thumb)?\.webp)")
MAX_BYTES=8_000_000

_lock=threading.Lock()
_pending={}

def cache_after_import(app,run):
    key=(app.root,run)
    with _lock:
        if key in _pending:
            _pending[key]=True
            return
        _pending[key]=False
    def worker():
        try:
            while True:
                cache(app,run)
                with _lock:
                    if not _pending[key]:
                        del _pending[key]
                        return
                    _pending[key]=False
        except Exception:
            with _lock:_pending.pop(key,None)
            raise
    threading.Thread(target=worker,daemon=True).start()


def download(url,listing):
    match=PATH.fullmatch(url)
    if not match or listing!="https://hithouse.app/listing/?id="+match[2]:
        raise ValueError("Ссылка не принадлежит этой галерее")
    conn=HTTPSConnection("hithouse.app",timeout=10,context=ssl.create_default_context())
    try:
        conn.request("GET",match[1],headers={"Accept":"image/webp,image/*"})
        response=conn.getresponse()
        if response.status!=200:raise OSError("HTTP "+str(response.status))
        raw=response.read(MAX_BYTES+1)
    finally:
        conn.close()
    if len(raw)>MAX_BYTES or not image_type(raw):raise ValueError("Файл не является фотографией объявления")
    if len(raw)>400000:
        with tempfile.TemporaryDirectory() as tmp:
            src=Path(tmp)/"photo.webp";dest=Path(tmp)/"photo.jpg"
            src.write_bytes(raw)
            subprocess.run(["sips","-Z","960","-s","format","jpeg","-s","formatOptions","78",str(src),"--out",str(dest)],
                           check=True,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
            raw=dest.read_bytes()
    if len(raw)>400000 or not image_type(raw):raise ValueError("Фотография слишком велика")
    return raw


def cache(app,run,limit=None):
    from search_progress import terminal
    def active(db):
        return setting(db,"run_id")==run and setting(db,"paused")!="1" and not terminal(db)
    with app.db("work") as db:
        if not active(db):return {"active":False}
        photos=[tuple(row) for row in db.execute("""SELECT p.villa,p.slot,p.url,p.source FROM villa_photos p
            JOIN hithouse_posts h ON h.listing=p.source AND h.villa=p.villa WHERE h.first_run=? AND p.bytes IS NULL
            ORDER BY p.villa,p.slot""",(run,))]
    def save(photo):
        vid,slot,url,listing=photo
        with app.db("work") as db:
            if not active(db):return "stopped"
        try:raw=download(url,listing)
        except (OSError,ValueError,subprocess.SubprocessError) as exc:return str(exc)[:140]
        with app.db("work") as db:
            if not active(db):return "stopped"
            from gallery import photo_revision
            stored=db.execute("UPDATE villa_photos SET bytes=?,mime=?,revision=? WHERE villa=? AND slot=? AND url=? AND bytes IS NULL",
                              (raw,image_type(raw),photo_revision(raw),vid,slot,url)).rowcount
            if stored:
                from photo_matches import signature
                db.execute("INSERT OR REPLACE INTO photo_signatures VALUES(?,?,?)",(vid,slot,signature(raw)))
        return "saved"
    from collections import Counter
    with ThreadPoolExecutor(max_workers=4) as pool:return dict(Counter(pool.map(save,photos[:limit])))


if __name__=="__main__":
    import argparse
    from app import App,BASE
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run")
    parser.add_argument("--limit",type=int)
    args=parser.parse_args()
    print(cache(App(BASE/"var"),args.run,args.limit),flush=True)
