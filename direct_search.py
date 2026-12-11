"""Read-only Marketplace collection through the active desktop chat.

Usage: direct_search.py RUN status | source AREA | reserve ITEM_ID | save | fail ITEM_ID | finish AREA --terms monthly yearly
save reads a JSON object from stdin: url, title, area, beds, published_on, monthly_idr, note,
phone, manifest (pageAssets manifest path), and optionally review (verify/excluded) plus reason.
"""
import argparse
import source_intake
import base64
import json
import re
import subprocess
import tempfile
from datetime import date, datetime
from pathlib import Path

from app import App, BASE
from core import BALI, add_villa, clean_url, now, put, review_candidate, save_monthly_fees, setting, uid, update_saved_terms
from gallery import PHOTO_LIMIT, video_cover
from listing_maps import save_capture
from run_control import batch_items
import search_progress as progress
from search_profile import MONTH, criteria, publication_allowed, rental_terms


def local_gallery(manifest, url):
    if not manifest:return []
    path=Path(manifest).resolve()
    assets=(Path(tempfile.gettempdir())/"browser-use"/"assets").resolve()
    if path.name!="manifest.json" or path.parent.parent!=assets:
        raise ValueError("Нужен manifest.json из pageAssets")
    photos=[]
    for asset in json.loads(path.read_text())["assets"][:PHOTO_LIMIT]:
        image=Path(asset["path"]).resolve()
        if image.parent!=path.parent:raise ValueError("Фото вне каталога галереи")
        raw=image.read_bytes()
        if len(raw)>400000:
            with tempfile.TemporaryDirectory() as tmp:
                output=Path(tmp)/"preview.jpg"
                subprocess.run(["sips","-Z","960","-s","format","jpeg","-s","formatOptions","80",
                                str(image),"--out",str(output)],check=True,stdout=subprocess.DEVNULL)
                raw=output.read_bytes()
        photos.append(dict(url=asset["url"],source=url,data=base64.b64encode(raw).decode()))
    return photos


def hit_photos(item,listing):
    local=local_gallery(item.get("manifest"),listing)
    urls=item.get("photo_urls")
    if urls is None:return local
    if not isinstance(urls,list) or len(urls)>PHOTO_LIMIT:raise ValueError(f"До {PHOTO_LIMIT} фото")
    from urllib.parse import urlsplit
    prefix="/media/"+listing.split("?id=")[1]+"/"
    def slot(url):
        parsed=urlsplit(url)
        if parsed.scheme!="https" or parsed.netloc!="hithouse.app" or not parsed.path.startswith(prefix):
            raise ValueError("Фото из другой карточки")
        filename=parsed.path[len(prefix):]
        if not re.fullmatch(r"[0-9]+(?:\.thumb)?\.webp",filename):raise ValueError("Неизвестный формат ссылки на фото")
        return filename.split(".")[0]
    by_slot={slot(photo["url"]):photo for photo in local}
    return [dict(by_slot.get(slot(url),{}),url=url,source=listing) for url in dict.fromkeys(urls)]


def listing_media(item, original, listing=None):
    photos=hit_photos(item,listing) if listing else local_gallery(item.get("manifest"),original)
    if not photos and listing and item.get("original_manifest"):
        photos=local_gallery(item["original_manifest"],original)
    if not photos and item.get("video_frame"):
        source=item.get("video_source") or original
        if source not in (original,listing):raise ValueError("Кадр относится к другому объявлению")
        photos=[video_cover(item["video_frame"],source)]
    return photos


def refresh_hit_terms(db,vid,item):
    row=db.execute("""SELECT v.*,c.villa,c.review,c.reason,c.monthly_idr,c.published,c.source_link,c.lease_term
        FROM villas v JOIN search_cards c ON c.villa=v.id WHERE v.id=?""",(vid,)).fetchone()
    if not row:return
    primary=row["source_link"]==item["listing"]
    if primary:save_monthly_fees(db,vid,item.get("monthly_extras_idr"))
    author=item.get("author_description")
    term,_=rental_terms(item)
    monthly_offer=(item.get("lease_term")=="monthly" or MONTH.search(author or item.get("note") or ""))
    if row["review"]=="yearly" and not term and monthly_offer:
        # A linked monthly offer takes precedence, even when the yearly feed was read first.
        data={key:row[key] for key in ("title","area","beds","pin")}
        data.update(item,published_on=item.get("published_on") or row["published"],source_link=item["listing"])
        review_candidate(db,vid,data)
    elif primary and author:
        update_saved_terms(db,{**dict(row),"author_description":author})
    if author and clean_url(item["url"])==row["url"]:
        db.execute("UPDATE villas SET author_description=? WHERE id=?",(author,vid))


def save_hit(db,run,item):
    """Store a screened feed entry by its original post, independently of the Marketplace quota."""
    listing=item["listing"]
    if not re.fullmatch(r"https://hithouse\.app/listing/\?id=[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}",listing):
        raise ValueError("Нужна ссылка на карточку HitHouse")
    if not item.get("phone"):
        phone=re.search(r"(?:wa\.me/|(?:whatsapp|WA)\s*[:·-]?\s*)(\+?62[\d -]{7,18}\d)",item.get("author_description") or item.get("note",""),re.I)
        if phone:item=dict(item,phone="+"+re.sub(r"\D","",phone[1]))
    original=clean_url(item["url"])
    post=re.fullmatch(r"https://www\.facebook\.com/(?:groups/[^/?#]+/(?:posts|permalink)|marketplace/item)/(\d+)/",original)
    if not post:raise ValueError("Нужен оригинал Facebook")
    profile=criteria(db,for_run=True)
    if item["area"] not in profile["areas"]:raise ValueError("Район вне поиска")
    first_post=date.fromisoformat(profile["published_from"])
    today=datetime.now(BALI).date()
    feed_day=date.fromisoformat(item["feed_day"])
    posted=date.fromisoformat(item["published_on"]) if item.get("published_on") else None
    if not first_post<=feed_day<=today:return "old"
    if not posted:return "unknown_date"
    if not first_post<=posted<=today:return "old"
    existing=db.execute("SELECT villa,first_run,created_card FROM hithouse_posts WHERE listing=?",(listing,)).fetchone()
    if existing:
        from gallery import save_photos
        if item.get("seller_telegram"):
            from core import bind
            bind(db,"telegram",item["seller_telegram"],existing[0])
        if existing["first_run"]==run and existing["created_card"] and any(item.get(k) for k in ("manifest","original_manifest","video_frame")):
            save_photos(db,existing["villa"],listing_media(item,original,listing))
        refresh_hit_terms(db,existing[0],item)
        if item.get("phone"):
            from core import bind,phone_key
            if db.execute("UPDATE villas SET phone=? WHERE id=? AND coalesce(phone,'')=''",(item["phone"],existing[0])).rowcount:
                bind(db,"whatsapp",phone_key(item["phone"]),existing[0])
        if item.get("map_image"):save_capture(db,original,item["map_image"])
        return "known"
    previous=db.execute("SELECT villa FROM hithouse_posts WHERE post_id=?",(post[1],)).fetchone()
    vid=previous[0] if previous else uid("villa",original)
    alias=clean_url(item.get("same_as"))
    if alias:
        match=db.execute("SELECT id FROM villas WHERE url=?",(alias,)).fetchone()
        if not match:raise ValueError("Указанный ранее сохранённый объект не найден")
        vid=match[0]
    known=db.execute("SELECT 1 FROM villas WHERE id=?",(vid,)).fetchone()
    if not known:
        photos=listing_media(item,original,listing)
        if item.get("photo_count",0)>len(photos):raise ValueError("Не все выбранные фото сохранены")
        data={k:item[k] for k in ("title","area","beds","monthly_idr","monthly_extras_idr","annual_idr","lease_term","published_on","note","phone","seller_telegram","housing_type","pin","author_description") if k in item}
        data.update(url=original,source=progress.HIT_NAME,intake_source_url=progress.HIT_URL,source_link=listing,photos=photos)
        vid=add_villa(db,data,True)
        if item.get("reason"):
            db.execute("UPDATE search_cards SET review='verify',reason=? WHERE villa=? AND review='new'",(item["reason"],vid))
    else:
        refresh_hit_terms(db,vid,item)
    db.execute("INSERT INTO hithouse_posts VALUES(?,?,?,?,?,?,?,?)",
               (listing,original,post[1],vid,feed_day.isoformat(),posted.isoformat() if posted else None,run,int(not known)))
    db.execute("INSERT OR IGNORE INTO source_villas VALUES(?,?)",(progress.HIT_URL,vid))
    if item.get("map_image"):save_capture(db,original,item["map_image"])
    return "linked" if known else "added"


def execute(app,run,action,value="",item=None):
    from service_limits import restriction,restrict
    with app.db("work") as db:
        db.execute("BEGIN IMMEDIATE")
        if setting(db,"run_id")!=run or setting(db,"paused")=="1" or progress.terminal(db):
            if action=="status":return {"active":False}
            raise ValueError("Прогон завершён или остановлен")
        profile=criteria(db,for_run=True)
        first_post=date.fromisoformat(profile["published_from"])
        def source(area):
            if area=="HitHouse" and setting(db,"progress_hit"):
                return db.execute("SELECT * FROM sources WHERE url=?",(progress.HIT_URL,)).fetchone()
            if area not in profile["areas"]:raise ValueError("Район вне поиска")
            row=db.execute("SELECT * FROM sources WHERE title=? ORDER BY rowid LIMIT 1",("Marketplace · "+area,)).fetchone()
            if not row:raise ValueError("Источник не найден")
            return row
        put(db,"direct_reader_beat",now())
        put(db,"search_dispatch","reading")
        if action=="status":
            seen=[r[0] for r in db.execute("SELECT url FROM villas WHERE url LIKE 'https://www.facebook.com/marketplace/item/%' UNION SELECT url FROM listing_aliases")]
            missing_authors=[dict(r) for r in db.execute("""SELECT h.listing,h.original,v.area,h.feed_day,h.posted FROM hithouse_posts h
                JOIN villas v ON v.id=h.villa JOIN search_cards c ON c.villa=v.id WHERE h.created_card=1 AND v.author_description=''
                AND c.review IN ('new','yearly','thinking','contacted','verify') AND h.feed_day>=? AND h.posted>=? AND v.area IN (SELECT value FROM json_each(?)) ORDER BY h.feed_day DESC LIMIT 15""",
                (profile["published_from"],profile["published_from"],json.dumps(profile["areas"])))]
            return dict(active=True,**profile,need_author=missing_authors,original_opens=int(setting(db,"original_opens","0")),checked=progress.snapshot(db,"work")["checked"],known=seen,
                        hit=progress.snapshot(db,"work")["hit"],known_hit=[r[0] for r in db.execute("SELECT listing FROM hithouse_posts")])
        if action=="source":
            src=source(value)
            hold=restriction(db,"telegram" if value=="HitHouse" else "facebook")
            if hold:return {"open":False,"reason":hold}
            progress.set_source(db,src)
            p=progress.snapshot(db,"work")
            return dict(phase=p["phase"],checked=p["checked"],counts=p["counts"],published_from=profile["published_from"],source_url=progress.browse_url(src["url"]),
                        search_terms=progress.SEARCH_TERMS)
        elif action=="hit-import":
            if not setting(db,"progress_hit"):raise ValueError("В этом прогоне нет HitHouse")
            if progress.HIT_URL in json.loads(setting(db,"progress_sources","{}")):raise ValueError("HitHouse уже завершён")
            entries=item.get("items",[])
            if not isinstance(entries,list) or len(entries)>15:raise ValueError("До 15 записей за одну операцию сохранения")
            seen=item.get("seen",[])
            if not isinstance(seen,list) or len(seen)>2500 or any(
                not isinstance(url,str) or not re.fullmatch(r"https://hithouse\.app/listing/\?id=[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}",url)
                for url in seen
            ):
                raise ValueError("Нужны ссылки на видимые карточки ленты HitHouse")
            src=source("HitHouse")
            progress.set_source(db,src)
            results=[save_hit(db,run,row) for row in entries]
            scanned=max(int(setting(db,"hit_scanned","0")),int(item.get("scanned",0)))
            put(db,"hit_scanned",str(scanned))
            if "scanned" in item:
                source_intake.record_total(db,src,scanned)
            source_intake.observe(db,src,set(seen))
            for entry,result in zip(entries,results):
                row=db.execute("""SELECT c.review FROM hithouse_posts h JOIN search_cards c ON c.villa=h.villa
                                  WHERE h.listing=?""",(entry["listing"],)).fetchone()
                outcome=progress.screening_result(row[0]) if row and result in ("added","linked","known") else "excluded"
                source_intake.review(db,src,entry["listing"],outcome)
            return dict(results=results,hit=progress.snapshot(db,"work")["hit"])
        elif action=="scan":
            src=source(value)
            ids=item["ids"]
            if not isinstance(ids,list) or len(ids)>2500 or any(not re.fullmatch(r"\d+",str(x)) for x in ids):
                raise ValueError("Нужны номера карточек, видимых в выдаче")
            source_intake.record_total(db,src,0)
            source_intake.observe(db,src,set(map(str,ids)))
            return {"observed":len(set(map(str,ids)))}
        elif action=="original":
            if hold:=restriction(db,"facebook"):return {"open":False,"reason":hold}
            url=clean_url(value)
            if not re.fullmatch(r"https://www\.facebook\.com/groups/[^/]+/(?:posts|permalink)/\d+/",url):
                raise ValueError("Нужна ссылка на оригинал в группе")
            used=int(setting(db,"original_opens","0"))
            post_id=url.rstrip("/").rsplit("/",1)[-1]
            seen=json.loads(setting(db,"original_post_ids","[]"))
            if post_id in seen:return {"open":False,"duplicate":True}
            if used+len(json.loads(setting(db,"run_urls","[]")))>=progress.LIMIT:return {"open":False,"full":True}
            put(db,"original_post_ids",json.dumps([*seen,post_id]))
            put(db,"original_opens",str(used+1))
            return {"open":True}
        elif action in ("reserve","fail","skip"):
            if not re.fullmatch(r"\d+",value):raise ValueError("Нужен номер объявления")
            url="https://www.facebook.com/marketplace/item/"+value+"/"
            if action in ("fail","skip"):
                result="failed" if action=="fail" else "excluded"
                progress.record(db,url,result)
                area=(item or {}).get("area")
                if area:
                    source_intake.review(db,source(area),value,result)
            else:
                if hold:=restriction(db,"facebook"):return {"open":False,"reason":hold}
                known=json.loads(setting(db,"run_urls","[]"))
                if url in known or db.execute("SELECT 1 FROM listing_aliases WHERE url=?",(url,)).fetchone() or db.execute("SELECT 1 FROM villas WHERE id=?",(uid("villa",url),)).fetchone():
                    return {"open":False,"duplicate":True}
                if not batch_items(db,[{"url":url}]):return {"open":False,"full":True}
                put(db,"progress_item",url)
                return {"open":True}
        elif action=="save":
            url=clean_url(item["url"])
            if url not in json.loads(setting(db,"run_urls","[]")):raise ValueError("Сначала reserve")
            src=source(item["source_area"])
            if not publication_allowed(item,datetime.now(BALI).date(),first_post):
                progress.record(db,url,"excluded")
                source_intake.review(db,src,url.rstrip("/").rsplit("/",1)[-1],"excluded")
                return {"saved":False,"reason":"Дата оригинала вне периода или не подтверждена"}
            data={k:item[k] for k in ("title","area","beds","published_on","monthly_idr","monthly_extras_idr","annual_idr","lease_term","note","phone","seller_telegram","housing_type","author_description","pin") if k in item}
            data.update(url=url,source="Facebook Marketplace",intake_source_url=src["url"],intake_source_title=src["title"],
                        source_link=url,photos=listing_media(item,url))
            review=item.get("review")
            if review and (review not in ("excluded","verify") or not item.get("reason")):raise ValueError("Нужна причина проверки или исключения")
            alias=clean_url(item.get("same_as"))
            if alias:
                other=db.execute("SELECT id FROM villas WHERE url=?",(alias,)).fetchone()
                if not other:raise ValueError("Не найдена исходная карточка дубля")
                vid=other[0]
                db.execute("INSERT OR IGNORE INTO listing_aliases VALUES(?,?)",(url,vid))
                if db.execute("SELECT villa FROM listing_aliases WHERE url=?",(url,)).fetchone()[0]!=vid:
                    raise ValueError("У объявления уже есть другая привязка")
            else:
                vid=add_villa(db,data,True)
            if review=="excluded" or (review=="verify" and not db.execute("SELECT lease_term FROM search_cards WHERE villa=?",(vid,)).fetchone()[0]):
                db.execute("UPDATE search_cards SET review=?,reason=? WHERE villa=? AND review IN ('new','yearly','verify','excluded')",
                           (review,item["reason"],vid))
            db.execute("INSERT OR IGNORE INTO source_villas VALUES(?,?)",(src["url"],vid))
            if item.get("map_image"):save_capture(db,url,item["map_image"])
            progress.saved(db,url,vid)
            outcome=db.execute("SELECT review FROM search_cards WHERE villa=?",(vid,)).fetchone()
            source_intake.review(db,src,url.rstrip("/").rsplit("/",1)[-1],
                                 progress.screening_result(outcome[0]) if outcome else "verify")
        elif action in ("finish","error"):
            src=source(value)
            if action=="finish" and setting(db,"term_search_run")==run:
                if set((item or {}).get("terms",[]))!=set(progress.SEARCH_TERMS):
                    raise ValueError("Подтверди проверенные сроки источника через --terms monthly yearly. Если часть выдачи недоступна, отметь error.")
            error=(item or {}).get("error","Источник недоступен") if action=="error" else ""
            if action=="error" and (item or {}).get("restricted"):
                restrict(db,"telegram" if value=="HitHouse" else "facebook",error,item.get("until",""))
            progress.finish_source(db,src,error)
            db.execute("UPDATE sources SET requested=0,last=?,error=? WHERE url=?",(now(),error,src["url"]))
        p=progress.snapshot(db,"work")
        return dict(phase=p["phase"],checked=p["checked"],counts=p["counts"])


if __name__=="__main__":
    import sys
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run")
    parser.add_argument("action",choices=["status","source","scan","reserve","original","save","fail","skip","finish","error","hit-import"])
    parser.add_argument("value",nargs="?",default="")
    parser.add_argument("--terms",nargs="+",choices=progress.SEARCH_TERMS,
                        help="Сроки аренды, проверенные в выдаче этого источника")
    parser.add_argument("--reason",help="Причина неполной проверки источника")
    parser.add_argument("--area",help="Район выдачи для результата skip или fail")
    parser.add_argument("--restricted",action="store_true");parser.add_argument("--until",default="")
    args=parser.parse_args()
    item=None
    if args.action in ("save","hit-import","scan"):item=json.load(sys.stdin)
    elif args.action in ("skip","fail") and args.area:item={"area":args.area}
    elif args.action=="finish":item={"terms":args.terms or []}
    elif args.action=="error" and args.reason:item={"error":args.reason,"restricted":args.restricted,"until":args.until}
    print(json.dumps(execute(App(BASE/"var"),args.run,args.action,args.value,item),ensure_ascii=False))
