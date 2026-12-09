"""Store the visible approximate map independently of listing photos and agent pins."""
import base64
import re
import struct

from core import clean_url
from gallery import image_type

FB_LISTING=re.compile(r"https://www\.facebook\.com/(?:marketplace/item|groups/[^/?#]+/(?:posts|permalink))/\d+/")


def dimensions(raw):
    if image_type(raw)=="image/png" and len(raw)>=33 and raw[12:16]==b"IHDR":
        return struct.unpack(">II",raw[16:24])
    if image_type(raw)=="image/jpeg" and raw.endswith(b"\xff\xd9"):
        pos=2
        while pos+4<=len(raw) and raw[pos]==255:
            pos+=1
            if raw[pos]==255:continue
            marker=raw[pos]
            length=int.from_bytes(raw[pos+1:pos+3],"big")
            if length<2 or pos+1+length>len(raw) or marker==0xda:break
            if marker in (0xc0,0xc1,0xc2) and length>=8:
                height,width=struct.unpack(">HH",raw[pos+4:pos+8])
                return width,height
            pos+=1+length
    raise ValueError("Нужен снимок карты в JPEG или PNG")


def save_capture(db,original,encoded):
    url=clean_url(original)
    if not FB_LISTING.fullmatch(url):
        raise ValueError("Нужна ссылка на оригинал объявления в Facebook")
    row=db.execute("""SELECT id FROM villas WHERE url=?
        UNION SELECT villa FROM hithouse_posts WHERE original=? UNION SELECT villa FROM listing_aliases WHERE url=?""",(url,url,url)).fetchall()
    if len(row)!=1:raise ValueError("Карточка с таким оригиналом не найдена или неоднозначна")
    if not isinstance(encoded,str) or not 0<len(encoded)<=2_800_000:
        raise ValueError("Нужен снимок карты до 2 МБ")
    raw=base64.b64decode(encoded,validate=True)
    if len(raw)>2_000_000:raise ValueError("Нужен снимок карты до 2 МБ")
    width,height=dimensions(raw)
    if not 100<=width<=4096 or not 60<=height<=4096:
        raise ValueError("Проверьте размер фрагмента карты")
    vid=row[0][0]
    db.execute("""INSERT INTO listing_maps(villa,source,bytes) VALUES(?,?,?)
        ON CONFLICT(villa) DO UPDATE SET source=excluded.source,bytes=excluded.bytes""",(vid,url,raw))
    return vid
