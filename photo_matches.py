"""Recognize repeated property galleries without combining sellers or chat histories."""
import io
from collections import defaultdict
from functools import lru_cache

from PIL import Image, ImageOps


def signature(raw):
    try:
        with Image.open(io.BytesIO(raw)) as original:
            if min(original.size)<80:return ""
            image=ImageOps.exif_transpose(original).convert("L").resize((17,8),Image.Resampling.LANCZOS)
            pix=list(image.getdata())
            if max(pix)-min(pix)<40:return ""
            bits=[pix[y*17+x]>pix[y*17+x+1] for y in range(8) for x in range(16)]
            if not 14<=sum(bits)<=114:return ""
            return format(int("".join("1" if b else "0" for b in bits),2),"032x")
    except (OSError,ValueError,Image.DecompressionBombError):
        return ""


def index_missing(db,limit=80):
    photos=db.execute("""SELECT p.villa,p.slot,p.bytes FROM villa_photos p LEFT JOIN photo_signatures s
        ON s.villa=p.villa AND s.slot=p.slot WHERE s.villa IS NULL AND p.bytes IS NOT NULL LIMIT ?""",(limit,)).fetchall()
    db.executemany("INSERT OR REPLACE INTO photo_signatures(villa,slot,signature) VALUES(?,?,?)",
                   [(p[0],p[1],signature(p[2])) for p in photos])
    return len(photos)


@lru_cache(maxsize=2)
def matches(rows):
    # Four equal 32-bit bands find all fingerprints with <=3 changed bits.
    buckets=defaultdict(list)
    evidence=defaultdict(list)
    for vid,fingerprint,area,beds,shared in rows:
        key=(area.casefold().strip(),beds,shared)
        if not key[0] or not beds:continue
        parts=[(key,i,fingerprint[i:i+8]) for i in range(0,32,8)]
        nearby={entry for band in parts for entry in buckets[band]}
        for other,old in nearby:
            if other==vid or bin(int(old,16)^int(fingerprint,16)).count("1")>3:continue
            pair=(other,vid)
            examples=evidence[pair]
            if len(examples)>=2:continue
            if all(bin(int(old,16)^int(a,16)).count("1")>12 and
                   bin(int(fingerprint,16)^int(b,16)).count("1")>12 for a,b in examples):
                examples.append((old,fingerprint))
        for band in parts:buckets[band].append((vid,fingerprint))
    return [p for p,examples in evidence.items() if len(examples)>=2]


def duplicate_cards(db):
    rows=tuple(tuple(r) for r in db.execute("""SELECT p.villa,p.signature,v.area,v.beds,c.shared
        FROM photo_signatures p JOIN search_cards c ON c.villa=p.villa JOIN villas v ON v.id=p.villa
        WHERE p.signature!='' ORDER BY p.villa,p.slot"""))
    peers=defaultdict(set)
    for a,b in matches(rows):
        peers[a].add(b)
        peers[b].add(a)
    if not peers:return {}
    ranked=db.execute("""SELECT c.villa,c.review,f.villa AS favorite FROM search_cards c
        LEFT JOIN favorites f ON c.villa=f.villa ORDER BY
        CASE WHEN c.review IN ('contacted','thinking','rejected') OR f.villa IS NOT NULL THEN 0
             WHEN c.review IN ('new','verify') THEN 1 WHEN c.review='yearly' THEN 2 ELSE 3 END,c.rowid""")
    visible=set()
    hidden={}
    for vid,review,favorite in ranked:
        representatives=peers[vid]&visible
        if representatives and not favorite and review in ('new','verify','yearly','excluded'):
            hidden[vid]=min(representatives)
        else:visible.add(vid)
    return hidden
