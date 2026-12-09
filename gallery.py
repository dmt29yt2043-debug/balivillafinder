"""Store property photos and durable local previews."""
import base64
import hashlib
from urllib.parse import urlsplit

PHOTO_LIMIT = 12

def image_type(raw):
    if raw.startswith(b"\xff\xd8\xff"): return "image/jpeg"
    if raw.startswith(b"\x89PNG\r\n\x1a\n"): return "image/png"
    if raw.startswith(b"RIFF") and raw[8:12]==b"WEBP": return "image/webp"
    return ""

def image_url(value):
    if not isinstance(value,str) or len(value)>12000: return ""
    try:
        link=urlsplit(value)
        return value if link.scheme=="https" and link.hostname and not link.username and not link.password else ""
    except ValueError: return ""

def save_photos(db,vid,photos):
    if not isinstance(photos,list):return
    existing={r["identity"]:r["slot"] for r in db.execute("SELECT identity,slot FROM villa_photos WHERE villa=?",(vid,))}
    for photo in photos:
        item=photo if isinstance(photo,dict) else {"url":photo}
        url=image_url(item.get("url"));raw=None;mime=None
        if item.get("data"):
            raw=base64.b64decode(item["data"],validate=True)
            if len(raw)>400000 or not (mime:=image_type(raw)):raise ValueError("Нужно изображение JPEG, PNG или WebP до 400 КБ")
        if not url and not raw:continue
        parsed=urlsplit(url)
        identity=parsed.path if (parsed.hostname or "").endswith(".fbcdn.net") else url
        identity=identity or hashlib.sha256(raw).hexdigest()
        slot=existing.get(identity)
        if slot is None:
            slot=next((i for i in range(1,PHOTO_LIMIT+1) if i not in existing.values()),None)
        if slot is None:continue
        existing[identity]=slot
        db.execute("""INSERT INTO villa_photos(villa,slot,identity,url,mime,bytes,source) VALUES(?,?,?,?,?,?,?)
                   ON CONFLICT(villa,slot) DO UPDATE SET url=excluded.url, mime=coalesce(excluded.mime,villa_photos.mime),
                   bytes=coalesce(excluded.bytes,villa_photos.bytes),source=coalesce(nullif(excluded.source,''),villa_photos.source)""",
                   (vid,slot,identity,url,mime,raw,image_url(item.get("source"))))
        if raw:
            from photo_matches import signature
            db.execute("INSERT OR REPLACE INTO photo_signatures VALUES(?,?,?)",(vid,slot,signature(raw)))

def photo_index(db,mode):
    out={}
    for r in db.execute("SELECT villa,slot,url,source,bytes IS NOT NULL AS cached FROM villa_photos ORDER BY slot"):
        url=f"/photos/{mode}/{r['villa']}/{r['slot']}" if r["cached"] else r["url"]
        out.setdefault(r["villa"],[]).append({"url":url,"source":r["source"]})
    return out
