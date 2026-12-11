"""Stage posts observed in a configured group, then import each post once per run."""
import argparse
import json
import re
import sys
from datetime import date, datetime
from urllib.parse import urlsplit

from core import BALI, add_villa, clean_url, now, setting, uid
from search_profile import criteria
from service_limits import restriction
from telegram_sources import AREAS_RU, candidate, channel_handle, ordinary_channel, publication_floor, Preview, telegram_read
import search_progress as progress
import source_intake

FB_GROUP = re.compile(r"/groups/([^/]+)(?:/user/(\d+))?/?$")
FB_POST = re.compile(r"/groups/([^/]+)/(?:posts|permalink)/(\d+)/?$")


def fb_group(url):
    parts = urlsplit(url)
    return FB_GROUP.fullmatch(parts.path) if parts.hostname == "www.facebook.com" else None


def fb_sources(db):
    return [dict(r) for r in db.execute("SELECT url,title FROM sources") if fb_group(r["url"])]


def guard(db, run, url):
    if setting(db, "run_id") != run or setting(db, "paused") == "1" or progress.terminal(db):
        raise ValueError("Прогон завершён или сменился")
    row = db.execute("SELECT * FROM sources WHERE url=?", (url,)).fetchone()
    if not row or not (ordinary_channel(url) or fb_group(url)):
        raise ValueError("Группа отсутствует в списке источников")
    return dict(row)


def totals(db, run, url):
    row = db.execute("""SELECT count(*), count(CASE WHEN done THEN 1 END), coalesce(sum(added),0)
                      FROM group_feed_posts WHERE run=? AND source_url=?""", (run,url)).fetchone()
    return dict(observed=row[0],scanned=row[1],pending=row[0]-row[1],added=row[2])


def stage(app, run, data):
    url = data["source"]
    posts = data["posts"]
    if not isinstance(posts,list) or len(posts)>500:raise ValueError("До 500 видимых публикаций за партию")
    with app.db("work") as db:
        db.execute("BEGIN IMMEDIATE")
        src=guard(db,run,url)
        profile = criteria(db,for_run=True)
        today = datetime.now(BALI).date()
        telegram = ordinary_channel(url)
        floor = publication_floor(profile,today) if telegram else date.fromisoformat(profile["published_from"])
        hold = restriction(db,"telegram" if telegram else "facebook")
        if hold:raise ValueError(hold)
        observed=[]
        for p in posts:
            day = date.fromisoformat(p["date"])
            if not floor<=day<=today:continue
            n = str(p["id"])
            if not re.fullmatch(r"[1-9]\d{0,19}",n):raise ValueError("Нужен номер видимого поста")
            if not telegram:
                parts=urlsplit(p["url"])
                post = FB_POST.fullmatch(parts.path)
                if parts.scheme!="https":raise ValueError("Нужен HTTPS-оригинал Facebook")
                if p.get("attached_marketplace") and not re.fullmatch(r"https://www\.facebook\.com/marketplace/item/\d+/",p["attached_marketplace"]):
                    raise ValueError("Нужна ссылка на прикреплённое объявление Marketplace")
                group = fb_group(url)
                if urlsplit(p["url"]).netloc!="www.facebook.com" or not post or post[2]!=n or post[1] not in (group[1],data.get("group_alias")):
                    raise ValueError("Публикация вне проверенной группы")
                if group[2] and str(p.get("author_id",""))!=group[2]:raise ValueError("Автор публикации не совпал")
            db.execute("""INSERT INTO group_feed_posts(run,source_url,post_id,payload)
                          VALUES(?,?,?,?) ON CONFLICT(run,source_url,post_id) DO UPDATE SET payload=excluded.payload
                          WHERE done=0 AND json_extract(group_feed_posts.payload,'$.pending')=1""",(run,url,n,json.dumps(p,ensure_ascii=False)))
            observed.append(n)
        source_intake.record_total(db,src,0)
        source_intake.observe(db,src,observed)
        if not telegram and data.get("title"):
            db.execute("UPDATE sources SET title=? WHERE url=?", (str(data["title"])[:180],url))
        return totals(db,run,url)


def telegram_item(app, src, p, profile, today):
    # Telegram Web already supplies original dates and captions. Only request media
    # for posts mentioning an active area. Public groups often omit album captions
    # on an individual photo's widget, so retain the caption from the actual thread.
    text=p.get("text","")
    if text and not any(re.search(r"\b(?:"+re.escape(a)+"|"+AREAS_RU[a]+r")\b",text,re.I) for a in profile["areas"]):
        return None
    handle=channel_handle(src["url"]).lower()
    page=Preview(handle)
    page.feed(telegram_read(app,f"https://t.me/{handle}/{p['id']}?embed=1&mode=tme"))
    page.close()
    post=next((v for v in page.posts if v["number"]==int(p["id"])),None)
    if post is None:raise ValueError("Telegram не отдал оригинал " + str(p["id"]))
    if not post["date"] or not publication_floor(profile,today)<=post["date"]<=today:return None
    if not "".join(post["parts"]).strip():post["parts"]=[text]
    return candidate(channel_handle(src["url"]),post,profile,today)


def exact_repost(db,item):
    # A long identical advert with the same listing reference or contact link
    # is one property even when an agent posts it in several public groups.
    body=item.get("author_description","")
    has_reference=re.search(r"(?:#\d+\b|https?://|@\w{4,}|\bV\d+\s*[–-])",body,re.I)
    if len(body)<100 or not (has_reference or len(set(re.findall(r"\w+",body.casefold())))>=65):
        return None
    return db.execute("""SELECT v.id FROM villas v JOIN search_cards c ON c.villa=v.id
                       WHERE v.author_description=? AND v.url LIKE 'https://t.me/%'
                       AND c.review<>'excluded' ORDER BY v.rowid LIMIT 1""",(body,)).fetchone()


def matched_villa(db, original, post, item, telegram, opened):
    if telegram and item is None:
        return None
    alias = db.execute("SELECT villa FROM listing_aliases WHERE url=? COLLATE NOCASE", (original,)).fetchone()
    if alias:
        return alias
    direct = db.execute("SELECT id FROM villas WHERE url=? COLLATE NOCASE", (original,)).fetchone()
    if direct or telegram:
        return direct or exact_repost(db, item)
    if post.get("attached_marketplace"):
        if str(post["id"]) not in opened:
            raise ValueError("Для привязки нужен проверенный оригинал группы")
        attached = db.execute("SELECT id FROM villas WHERE url=?", (post["attached_marketplace"],)).fetchone()
        if not attached:
            raise ValueError("Сначала сохрани прикреплённую карточку Marketplace")
        return attached
    return db.execute("SELECT villa FROM hithouse_posts WHERE post_id=?", (str(post["id"]),)).fetchone()


def drain(app,run,url):
    with app.db("work") as db:
        src=guard(db,run,url)
        profile=criteria(db,for_run=True)
        posts=db.execute("SELECT post_id,payload FROM group_feed_posts WHERE run=? AND source_url=? AND done=0 ORDER BY rowid",(run,url)).fetchall()
    today=datetime.now(BALI).date()
    telegram=ordinary_channel(url)
    for n,payload in posts:
        p=json.loads(payload)
        with app.db("work") as db:
            guard(db,run,url)
            held=restriction(db,"telegram" if telegram else "facebook")
            if held:raise ValueError(held)
            opened=json.loads(setting(db,"original_post_ids","[]")) if not telegram else []
        if telegram:
            item=telegram_item(app,src,p,profile,today)
            original=f"https://t.me/{channel_handle(url)}/{n}"
        else:
            item=p.get("listing")
            original=clean_url(p["url"])
            if item:
                if n not in opened:
                    raise ValueError("Сначала разрешение direct_search.py RUN original для открытого оригинала")
                if item.get("area") not in profile["areas"] or item.get("housing_type") not in profile["housing"]:item=None
                else:
                    from direct_search import listing_media
                    item=dict(item,url=original,published_on=p["date"],photos=listing_media(item,original))
        with app.db("work") as db:
            known=matched_villa(db,original,p,item,telegram,opened)
        if not known and p.get("pending") and not item:continue
        if item and not known and telegram:
            for photo in item["photos"]:telegram_read(app,photo["url"],photo=photo)
        with app.db("work") as db:
            db.execute("BEGIN IMMEDIATE")
            guard(db,run,url)
            if not db.execute("""UPDATE group_feed_posts SET done=1 WHERE run=? AND source_url=?
                                 AND post_id=? AND done=0 AND payload=?""",(run,url,n,payload)).rowcount:continue
            known=matched_villa(db,original,p,item,telegram,opened)
            vid=known[0] if known else None
            if not vid and item:
                vid=uid("villa",original)
                exists=db.execute("SELECT 1 FROM villas WHERE id=?",(vid,)).fetchone()
                vid=add_villa(db,dict(item,source=src["title"],intake_source_url=url,source_link=original,contact_mode=src["mode"]),True)
                if not exists:db.execute("UPDATE group_feed_posts SET added=1 WHERE run=? AND source_url=? AND post_id=?",(run,url,n))
            if vid and p.get("attached_marketplace"):
                attached=p["attached_marketplace"]
                if attached in json.loads(setting(db,"run_urls","[]")) and not db.execute(
                    """SELECT 1 FROM group_feed_posts WHERE run=? AND added=1
                       AND json_extract(payload,'$.attached_marketplace')=?""",(run,attached)).fetchone():
                    db.execute("UPDATE group_feed_posts SET added=1 WHERE run=? AND source_url=? AND post_id=?",(run,url,n))
                    # The group supplied the original, Marketplace imported its attached listing.
                    db.execute("""UPDATE source_intake SET source_url=?,source_title=?
                        WHERE villa=? AND run=? AND source_url LIKE '%facebook.com/marketplace/%'
                        AND villa=(SELECT id FROM villas WHERE url=?)""",(url,src["title"],vid,run,attached))
            if known and (item or p.get("attached_marketplace")) and vid!=uid("villa",original):
                db.execute("INSERT OR IGNORE INTO listing_aliases VALUES(?,?)",(original,vid))
            if vid and item and item.get("map_image") and not telegram:
                from listing_maps import save_capture
                save_capture(db,original,item["map_image"])
            if vid:db.execute("INSERT OR IGNORE INTO source_villas VALUES(?,?)",(url,vid))
            review=db.execute("SELECT review FROM search_cards WHERE villa=?",(vid,)).fetchone() if vid else None
            source_intake.review(db,src,n,progress.screening_result(review[0]) if review else "excluded")
    with app.db("work") as db:return totals(db,run,url)


def finish(app,run,url,reason="",restricted=False,until=""):
    with app.db("work") as db:
        db.execute("BEGIN IMMEDIATE")
        src=guard(db,run,url)
        counts=totals(db,run,url)
        if counts["pending"] and not reason:raise ValueError("Сначала обработай сохранённые публикации")
        if restricted:
            from service_limits import restrict
            if not reason:raise ValueError("Нужна причина ограничения")
            restrict(db,"telegram" if ordinary_channel(url) else "facebook",reason,until)
        db.execute("INSERT OR REPLACE INTO group_feed_attempts VALUES(?,?,?,?,?,?)",
                   (url,now(),reason,counts["observed"],counts["scanned"],counts["added"]))
        if not reason:
            db.execute("INSERT OR REPLACE INTO channel_checks VALUES(?,?,?,?)",(url,run,counts["scanned"],counts["added"]))
        db.execute("UPDATE sources SET requested=0,error=?,last=CASE WHEN ?='' THEN ? ELSE last END WHERE url=?",(reason,reason,now(),url))
        progress.finish_source(db,src,reason)
        return counts


if __name__=="__main__":
    from app import App,BASE
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run");parser.add_argument("action",choices=("list","stage","drain","finish","error"))
    parser.add_argument("source",nargs="?",default="");parser.add_argument("--reason",default="")
    parser.add_argument("--restricted",action="store_true");parser.add_argument("--until",default="")
    a=parser.parse_args();app=App(BASE/"var")
    if a.action=="list":
        with app.db("work") as db:
            active=setting(db,"run_id")==a.run and setting(db,"paused")!="1" and not progress.terminal(db)
            finished=json.loads(setting(db,"progress_sources","{}"))
            result=dict(active=active,reason=restriction(db,"facebook"),groups=[s for s in fb_sources(db) if s["url"] not in finished] if active else [])
            if active:
                for group in result["groups"]:
                    group["pending"]=[dict(r) for r in db.execute("""SELECT post_id AS id,json_extract(payload,'$.url') AS url,
                        json_extract(payload,'$.date') AS date FROM group_feed_posts WHERE run=? AND source_url=? AND done=0
                        ORDER BY json_extract(payload,'$.date') DESC,post_id DESC""",(a.run,group["url"]))]
    elif a.action=="stage":result=stage(app,a.run,json.load(sys.stdin))
    elif a.action=="drain":result=drain(app,a.run,a.source)
    elif a.action=="error" and not a.reason:parser.error("Укажи --reason")
    else:result=finish(app,a.run,a.source,a.reason,a.restricted,a.until)
    print(json.dumps(result,ensure_ascii=False))
