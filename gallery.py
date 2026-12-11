"""Store property photos and durable local previews."""
import base64
import hashlib
import io
from functools import lru_cache
from urllib.parse import urlsplit
from PIL import Image, ImageOps

PHOTO_LIMIT = 12
# Ordinary media identities are HTTPS URLs, CDN paths, or SHA-256 hex digests.
FRAME_IDENTITY = "video-frame"

def video_cover(encoded, source):
    """Normalize a browser capture of the visible listing video into one gallery image."""
    if not isinstance(encoded,str) or not 0<len(encoded)<=3_000_000:
        raise ValueError("Нужен снимок кадра до 2,25 МБ")
    try:
        with Image.open(io.BytesIO(base64.b64decode(encoded,validate=True))) as image:
            if image.format not in ("PNG","JPEG","WEBP") or image.width*image.height>12_000_000 or min(image.size)<64:
                raise ValueError("Нужен видимый кадр видео")
            frame=ImageOps.exif_transpose(image).convert("RGB")
            frame.thumbnail((1200,1200),Image.Resampling.LANCZOS)
            while True:
                out=io.BytesIO()
                frame.save(out,"WEBP",quality=84,method=3)
                if out.tell()<=400_000:break
                frame.thumbnail((frame.width*3//4,frame.height*3//4),Image.Resampling.LANCZOS)
    except (ValueError,OSError,Image.DecompressionBombError) as exc:
        raise ValueError("Не удалось прочитать изображение кадра") from exc
    return dict(kind="video_frame",source=source,data=base64.b64encode(out.getvalue()).decode())

@lru_cache(maxsize=128)
def photo_preview(raw, variant):
    """Tiles match the cover crop. The detail preview keeps the entire frame."""
    try:
        with Image.open(io.BytesIO(raw)) as source:
            if source.width * source.height > 24_000_000 or getattr(source, "is_animated", False):
                return raw
            image = ImageOps.exif_transpose(source)
            if variant=="view":
                if source.format=="WEBP" and image.width<=960 and image.height<=840:return raw
                image.thumbnail((960,840),Image.Resampling.LANCZOS)
            else:
                width=min(int(variant),image.width,max(1,round(image.height*1.7)))
                image=ImageOps.fit(image,(width,max(1,round(width/1.7))),method=Image.Resampling.LANCZOS)
            buf = io.BytesIO()
            image.save(buf, format="WEBP", quality=85, method=3)
            candidate = buf.getvalue()
            return candidate if len(candidate) < len(raw) else raw
    except (OSError, ValueError, Image.DecompressionBombError):
        return raw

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

def photo_revision(raw):
    return hashlib.sha256(raw).hexdigest()[:24]

def save_photos(db,vid,photos):
    if not isinstance(photos,list):return
    existing={r["identity"]:r["slot"] for r in db.execute("SELECT identity,slot FROM villa_photos WHERE villa=?",(vid,))}
    for photo in photos:
        item=photo if isinstance(photo,dict) else {"url":photo}
        frame=item.get("kind")=="video_frame"
        if frame and existing and FRAME_IDENTITY not in existing:continue
        url=image_url(item.get("url"));raw=None;mime=None
        if item.get("data"):
            raw=base64.b64decode(item["data"],validate=True)
            if len(raw)>400000 or not (mime:=image_type(raw)):raise ValueError("Нужно изображение JPEG, PNG или WebP до 400 КБ")
        if not url and not raw:continue
        parsed=urlsplit(url)
        identity=parsed.path if (parsed.hostname or "").endswith(".fbcdn.net") else url
        identity=FRAME_IDENTITY if frame else identity or hashlib.sha256(raw).hexdigest()
        if not frame and FRAME_IDENTITY in existing:
            slot=existing.pop(FRAME_IDENTITY)
            db.execute("DELETE FROM photo_signatures WHERE villa=? AND slot=?",(vid,slot))
            db.execute("DELETE FROM villa_photos WHERE villa=? AND slot=?",(vid,slot))
        slot=existing.get(identity)
        if slot is None:
            slot=next((i for i in range(1,PHOTO_LIMIT+1) if i not in existing.values()),None)
        if slot is None:continue
        existing[identity]=slot
        db.execute("""INSERT INTO villa_photos(villa,slot,identity,url,mime,bytes,source,revision) VALUES(?,?,?,?,?,?,?,?)
                   ON CONFLICT(villa,slot) DO UPDATE SET url=excluded.url, mime=coalesce(excluded.mime,villa_photos.mime),
                   revision=CASE WHEN excluded.bytes IS NULL THEN villa_photos.revision ELSE excluded.revision END,
                   bytes=coalesce(excluded.bytes,villa_photos.bytes),source=coalesce(nullif(excluded.source,''),villa_photos.source)""",
                   (vid,slot,identity,url,mime,raw,image_url(item.get("source")),photo_revision(raw) if raw else "base"))
        if raw:
            from photo_matches import signature
            db.execute("INSERT OR REPLACE INTO photo_signatures VALUES(?,?,?)",(vid,slot,signature(raw)))

def photo_index(db,mode):
    out={}
    for r in db.execute("SELECT villa,slot,identity,url,source,revision,bytes IS NOT NULL AS cached FROM villa_photos ORDER BY slot"):
        url=f"/photos/{mode}/{r['villa']}/{r['slot']}?v={r['revision']}" if r["cached"] else r["url"]
        frame=r["identity"]==FRAME_IDENTITY
        photo={"url":url,"source":r["source"]}
        if frame:photo["kind"]="video_frame"
        out.setdefault(r["villa"],[]).append(photo)
    return out
