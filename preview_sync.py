"""Build versioned photo previews for the public panel."""
import io
import re
import tarfile

from gallery import image_type, photo_preview

VARIANTS = ("480", "640", "800", "view")
PHOTO = re.compile(r"/scout-preview/([a-f0-9]{24})/([1-9]\d*)/([a-f0-9]{24}|base)/(480|640|800|view)")
EXTENSIONS = {"image/webp":"webp", "image/jpeg":"jpg", "image/png":"png"}


def catalog(db):
    return [list(r) for r in db.execute("""SELECT p.villa,p.slot,p.revision FROM villa_photos p
        JOIN villas v ON v.id=p.villa LEFT JOIN search_cards c ON c.villa=p.villa
        WHERE p.bytes IS NOT NULL ORDER BY CASE c.review WHEN 'new' THEN 0 WHEN 'verify' THEN 0
        WHEN 'contacted' THEN 1 WHEN 'thinking' THEN 2 ELSE 3 END, c.published DESC, p.villa, p.slot""")]


def bundle(db, villa, slots):
    out=io.BytesIO()
    with tarfile.open(fileobj=out,mode="w") as archive:
        for slot,revision,raw in db.execute("SELECT slot,revision,bytes FROM villa_photos WHERE villa=? AND bytes IS NOT NULL ORDER BY slot",(villa,)):
            if slot not in slots:continue
            for variant in VARIANTS:
                preview=photo_preview(raw,variant)
                extension=EXTENSIONS[image_type(preview)]
                item=tarfile.TarInfo(f"{villa}/{slot}/{revision}/{variant}.{extension}")
                item.size=len(preview)
                archive.addfile(item,io.BytesIO(preview))
    return out.getvalue()
