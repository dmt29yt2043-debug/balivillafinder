"""Recognize repeated property galleries without combining sellers or chat histories."""
import io
import re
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
def photo_evidence(rows):
    # Four equal 32-bit bands find all fingerprints with <=3 changed bits.
    buckets=defaultdict(list)
    evidence=defaultdict(list)
    for vid,fingerprint,area,beds,shared in rows:
        if not beds:continue
        key=(beds,shared)
        districts=frozenset(re.findall(r"[\w]+",(area or "").casefold()))
        parts=[(key,i,fingerprint[i:i+8]) for i in range(0,32,8)]
        nearby={entry for band in parts for entry in buckets[band]}
        for other,old,previous_districts in nearby:
            if other==vid or bin(int(old,16)^int(fingerprint,16)).count("1")>3:continue
            pair=(other,vid)
            examples=evidence[(pair,bool(districts & previous_districts))]
            if len(examples)>=2:continue
            if all(bin(int(old,16)^int(a,16)).count("1")>12 and
                   bin(int(fingerprint,16)^int(b,16)).count("1")>12 for a,b in examples):
                examples.append((old,fingerprint))
        for band in parts:buckets[band].append((vid,fingerprint,districts))
    return {pair:len(examples) for (pair,nearby_area),examples in evidence.items()
            if nearby_area or len(examples)>=2}


def matches(rows):
    return [pair for pair,count in photo_evidence(rows).items() if count>=2]

def matching_descriptions(villas):
    groups=defaultdict(list)
    for villa in villas:
        words=re.findall(r"\w+",(villa.get("author_description") or "").casefold())
        if len(words)>=25 and len(set(words))>=15:
            groups[tuple(words)].append(villa["id"])
    return {vid:[other for other in group if other!=vid]
            for group in groups.values() if len(group)>1 for vid in group}


def duplicate_cards(db):
    rows=tuple(tuple(r) for r in db.execute("""SELECT p.villa,p.signature,v.area,v.beds,c.shared
        FROM photo_signatures p JOIN search_cards c ON c.villa=p.villa JOIN villas v ON v.id=p.villa
        WHERE p.signature!='' ORDER BY p.villa,p.slot"""))
    peers=defaultdict(set)
    candidates=defaultdict(dict)
    areas={vid:(area or "").strip().casefold() for vid,_,area,_,_ in rows}
    for (a,b),count in photo_evidence(rows).items():
        candidates[a][b]=candidates[b][a]=count
        if count>=2 and areas[a] and areas[a]==areas[b]:
            peers[a].add(b)
            peers[b].add(a)
    if not peers:return {},candidates
    ranked=db.execute("""SELECT c.villa,c.review,f.villa AS favorite FROM search_cards c
        LEFT JOIN favorites f ON c.villa=f.villa LEFT JOIN opened_listings o ON o.villa=c.villa ORDER BY
        CASE WHEN c.review IN ('contacted','thinking','rejected') OR f.villa IS NOT NULL THEN 0
             WHEN o.villa IS NOT NULL THEN 1 WHEN c.review IN ('new','verify') THEN 2
             WHEN c.review='yearly' THEN 3 ELSE 4 END,c.rowid""")
    visible=set()
    hidden={}
    for vid,review,favorite in ranked:
        representatives=peers[vid]&visible
        if representatives and not favorite and review in ('new','verify','yearly','excluded'):
            hidden[vid]=min(representatives)
        else:visible.add(vid)
    return hidden,candidates
