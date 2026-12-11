"""Progress of the current collection pass. Reservations and saved cards are separate."""
import json
from datetime import datetime, timedelta
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from core import BALI, clean_url, log, now, put, setting
from search_profile import criteria, DEFAULT_CRITERIA

LIMIT = 15
HIT_URL = "https://t.me/HitHouseApp"
HIT_NAME = "HitHouse App"
SEARCH_TERMS = ("monthly","yearly")
MARKET_DESCRIPTION = "Помесячная и годовая аренда"
HIT_DESCRIPTION = "Помесячная и годовая аренда · оригиналы Facebook"


def browse_url(source):
    parts=urlsplit(source)
    if parts.hostname!="www.facebook.com" or parts.path.rstrip("/")!="/marketplace/search":return source
    query=dict(parse_qsl(parts.query,keep_blank_values=True))
    query.pop("daysSinceListed",None)
    query["sortBy"]="creation_time_descend"
    return urlunsplit(parts._replace(query=urlencode(query)))


def marketplace_sources(db):
    areas=criteria(db,for_run=True)["areas"]
    selected={"Marketplace · "+area for area in areas}
    by_area={}
    additional=set()
    for row in db.execute("SELECT url,title FROM sources WHERE url LIKE 'https://www.facebook.com/marketplace%' ORDER BY rowid"):
        if row["title"] in selected:by_area.setdefault(row["title"],row["url"])
        elif areas==DEFAULT_CRITERIA["areas"] and not row["title"].startswith("Marketplace · "):additional.add(row["url"])
    return set(by_area.values()) | additional


def begin(db, run):
    for key in ("progress_end","progress_outcome","direct_reader_beat","search_dispatch","dispatch_at"):
        put(db,key,"")
    put(db, "progress_run", run)
    put(db, "progress_started", now())
    put(db, "progress_items", "{}")
    put(db, "progress_sources", "{}")
    put(db, "progress_source", "")
    put(db, "progress_item", "")
    dual=bool(setting(db,"search_chat"))
    put(db,"progress_hit","1" if dual else "")
    put(db,"term_search_run",run if dual else "")
    put(db,"hit_scanned","0")
    put(db,"original_opens","0")
    put(db,"original_post_ids","[]")
    db.execute("UPDATE sources SET requested=0 WHERE title LIKE 'Marketplace · %'")
    for area in criteria(db,for_run=True)["areas"]:
        title="Marketplace · "+area
        existing=db.execute("UPDATE sources SET requested=1,error='',description=? WHERE title=?",(MARKET_DESCRIPTION,title))
        if not existing.rowcount:
            url="https://www.facebook.com/marketplace/search/?"+urlencode({"query":"villa "+area,"sortBy":"creation_time_descend"})
            db.execute("""INSERT INTO sources(url,title,mode,description,requested) VALUES(?,?,'review',?,1)
                       ON CONFLICT(url) DO UPDATE SET title=excluded.title,description=excluded.description,requested=1,error=''""",
                       (url,title,MARKET_DESCRIPTION))
    from telegram_sources import ordinary_channel
    for (url,) in db.execute("SELECT url FROM sources").fetchall():
        if ordinary_channel(url):db.execute("UPDATE sources SET requested=1,error='' WHERE url=?",(url,))
    if dual:
        from group_feeds import fb_sources
        for src in fb_sources(db):
            db.execute("UPDATE sources SET requested=1,error='' WHERE url=?",(src["url"],))
        # Keep unresolved observed posts across runs within the publication window.
        floor=criteria(db,for_run=True)["published_from"]
        db.execute("""INSERT OR IGNORE INTO group_feed_posts(run,source_url,post_id,payload)
                      SELECT ?,source_url,post_id,payload FROM group_feed_posts
                      WHERE run<>? AND done=0 AND json_extract(payload,'$.pending')=1
                      AND json_extract(payload,'$.date')>=?""",(run,run,floor))
        db.execute("DELETE FROM group_feed_posts WHERE run<>?",(run,))
        db.execute("""INSERT INTO sources(url,title,mode,description,requested) VALUES(?,?,'review',?,1)
            ON CONFLICT(url) DO UPDATE SET requested=1,error='',description=excluded.description""",
            (HIT_URL,HIT_NAME,HIT_DESCRIPTION))


def terminal(db):
    return bool(setting(db,"progress_end"))


def end(db,outcome):
    if terminal(db):return
    put(db,"progress_outcome",outcome)
    put(db,"progress_end",now())
    put(db,"progress_item","")
    put(db,"progress_source","")
    log(db,"Поиск","Проверка партии завершена" if outcome=="complete" else "Проверка партии прервана")


def set_source(db, src):
    put(db, "progress_source", src["title"])
    put(db, "progress_item", "")


def expire_start(db, clock=None):
    sent=setting(db,"dispatch_at")
    if terminal(db) or not sent or setting(db,"search_dispatch")!="sending":return
    if (clock or datetime.now(BALI))-datetime.fromisoformat(sent)>timedelta(minutes=3):
        put(db,"search_dispatch","unconfirmed")
        end(db,"dispatch_error")


def finish_source(db, src, error):
    sources=json.loads(setting(db,"progress_sources","{}"))
    sources[src["url"]]=str(error or "")[:250]
    put(db,"progress_sources",json.dumps(sources,ensure_ascii=False))
    from telegram_sources import ordinary_channel
    if not ordinary_channel(src["url"]):
        put(db,"progress_source","")
        put(db,"progress_item","")
    check_end(db)


def channels_finished(db,sources):
    from telegram_sources import ordinary_channel
    return all(r[0] in sources for r in db.execute("SELECT url FROM sources") if ordinary_channel(r[0]))


def check_end(db):
    sources=json.loads(setting(db,"progress_sources","{}"))
    market=marketplace_sources(db)
    checked=len(json.loads(setting(db,"progress_items","{}")))
    confirms_each_source=bool(setting(db,"term_search_run") and setting(db,"term_search_run")==setting(db,"progress_run"))
    market_done=(checked>=LIMIT and not confirms_each_source) or bool(market and market.issubset(sources))
    if setting(db,"progress_hit"):
        from group_feeds import fb_sources
        if any(src["url"] not in sources for src in fb_sources(db)):return
    if market_done and channels_finished(db,sources) and (not setting(db,"progress_hit") or HIT_URL in sources):
        end(db,"source_error" if any(sources.values()) else "complete")


def record(db, url, result):
    url=clean_url(url)
    if not url or url not in json.loads(setting(db,"run_urls","[]")):return
    items=json.loads(setting(db,"progress_items","{}"))
    items[url]=result
    put(db,"progress_items",json.dumps(items,ensure_ascii=False))
    if setting(db,"progress_item")==url:put(db,"progress_item","")
    if len(items)>=LIMIT:check_end(db)


def screening_result(review):
    return review if review in ("verify","yearly","excluded") else "match"


def saved(db, url, villa):
    row=db.execute("SELECT review FROM search_cards WHERE villa=?",(villa,)).fetchone()
    if row:record(db,url,screening_result(row[0]))


def snapshot(db, mode, clock=None):
    clock=clock or datetime.now(BALI)
    paused=setting(db,"paused")=="1"
    run=setting(db,"progress_run") or setting(db,"run_id")
    begun=setting(db,"progress_started")
    items=json.loads(setting(db,"progress_items","{}"))
    sources=json.loads(setting(db,"progress_sources","{}"))
    reserved=len(json.loads(setting(db,"run_urls","[]")))
    counts={key:list(items.values()).count(key) for key in ("match","verify","yearly","excluded","failed")}
    source=setting(db,"progress_source")
    current=setting(db,"progress_item")
    beat=setting(db,"direct_reader_beat") if setting(db,"search_chat") else max(setting(db,"reader_heartbeat"),setting(db,"direct_reader_beat"))
    online=bool(beat and clock-datetime.fromisoformat(beat)<timedelta(seconds=110))
    valid_sources=marketplace_sources(db)
    errors=[msg for msg in sources.values() if msg]
    finished=bool(valid_sources and valid_sources.issubset(sources))
    dual=bool(setting(db,"progress_hit"))
    hit=None
    if dual:
        totals=db.execute("SELECT count(*),coalesce(sum(created_card),0) FROM hithouse_posts WHERE first_run=?",(run,)).fetchone()
        hit=dict(scanned=int(setting(db,"hit_scanned","0")),posts=totals[0],added=totals[1],
                 done=HIT_URL in sources,error=sources.get(HIT_URL,""))
    dispatch=setting(db,"search_dispatch")
    if paused:phase="stopped"
    elif terminal(db):phase=setting(db,"progress_outcome")
    elif dispatch in ("failed","unconfirmed"):phase="dispatch_error"
    elif mode=="demo":phase="demo"
    elif not dual and (len(items)>=LIMIT or (not current and not source and finished)) and channels_finished(db,sources):
        phase="source_error" if errors else "complete"
    elif not online and dispatch in ("sending","queued"):
        phase="dispatch_wait"
    elif not online:phase="offline"
    elif current:phase="reading"
    elif source:phase="searching"
    elif errors:phase="waiting"
    else:phase="waiting"
    channels=[dict(r) for r in db.execute("""SELECT s.url,s.title,c.scanned,c.added,s.error FROM channel_checks c
                      JOIN sources s ON s.url=c.source_url WHERE c.run=? ORDER BY s.title""",(run,))]
    return dict(channels=channels,run=run,phase=phase,paused=paused,started=begun,limit=LIMIT,reserved=reserved,original_opens=int(setting(db,"original_opens","0")),checked=len(items),hit=hit,
        counts=counts,source=source,current=current,dispatch=dispatch,finished=terminal(db),updated=setting(db,"progress_end") or max(beat,setting(db,"dispatch_at"),begun),connected=online,error=errors[-1] if errors else "",sources_done=len(sources),areas=criteria(db,for_run=True)["areas"])
