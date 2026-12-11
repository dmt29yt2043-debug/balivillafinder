"""Local pipeline. All broker communication terminates in the drafts table."""
import hashlib
import json
import re
import sqlite3
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit
from gallery import PHOTO_LIMIT, save_photos
import search_profile
import source_intake

BALI = timezone(timedelta(hours=8), "WITA")
VISIT = 20
BUFFER = 10
RENTED_STATUS = "Уже сдана"
PHOTO_TABLE = f"""CREATE TABLE IF NOT EXISTS villa_photos (
 villa TEXT REFERENCES villas(id) ON DELETE CASCADE, slot INTEGER CHECK(slot BETWEEN 1 AND {PHOTO_LIMIT}),
 identity TEXT, url TEXT, mime TEXT, bytes BLOB, source TEXT, revision TEXT NOT NULL DEFAULT 'base', PRIMARY KEY(villa,slot)
);"""
SCHEMA = """
CREATE TABLE IF NOT EXISTS villas (
 id TEXT PRIMARY KEY, title TEXT NOT NULL, url TEXT, phone TEXT, beds TEXT, price TEXT,
 area TEXT, agent TEXT, source TEXT, note TEXT, available TEXT DEFAULT 'unknown',
 visit TEXT DEFAULT 'none', next_step TEXT DEFAULT '', ref TEXT DEFAULT '', pin TEXT DEFAULT '',
 alternative INTEGER DEFAULT 0, closed INTEGER DEFAULT 0, sheetrow INTEGER, sheet_status TEXT DEFAULT '',
 sheet_phone TEXT DEFAULT '', dirty INTEGER DEFAULT 0, personal_note TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS favorites (
 villa TEXT PRIMARY KEY REFERENCES villas(id) ON DELETE CASCADE
);
CREATE TABLE IF NOT EXISTS opened_listings (
 villa TEXT PRIMARY KEY REFERENCES villas(id) ON DELETE CASCADE
);
CREATE TABLE IF NOT EXISTS deferred_conversations (
 villa TEXT PRIMARY KEY REFERENCES villas(id) ON DELETE CASCADE
);
CREATE TABLE IF NOT EXISTS photo_signatures (
 villa TEXT REFERENCES villas(id) ON DELETE CASCADE, slot INTEGER, signature TEXT NOT NULL, PRIMARY KEY(villa,slot)
);
CREATE TABLE IF NOT EXISTS monthly_fees (
 villa TEXT PRIMARY KEY REFERENCES villas(id) ON DELETE CASCADE,
 extras_idr INTEGER NOT NULL CHECK(extras_idr>=0)
);
CREATE TABLE IF NOT EXISTS search_cards (
 villa TEXT PRIMARY KEY REFERENCES villas(id) ON DELETE CASCADE, review TEXT NOT NULL,
 published TEXT, monthly_idr INTEGER, shared INTEGER NOT NULL, reason TEXT, source_link TEXT,
 return_to_excluded INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS threads (channel TEXT, thread TEXT, villa TEXT REFERENCES villas(id), PRIMARY KEY(channel,thread,villa));
CREATE TABLE IF NOT EXISTS messages (
 id TEXT PRIMARY KEY, channel TEXT, thread TEXT, villa TEXT, stamp TEXT, direction TEXT, body TEXT, revision INTEGER DEFAULT 1
);
CREATE TABLE IF NOT EXISTS dismissed_replies (
 villa TEXT REFERENCES villas(id) ON DELETE CASCADE, message TEXT REFERENCES messages(id) ON DELETE CASCADE,
 revision INTEGER NOT NULL, PRIMARY KEY(villa,message,revision)
);
CREATE TABLE IF NOT EXISTS manual_viewing_agreements (
 villa TEXT PRIMARY KEY REFERENCES villas(id) ON DELETE CASCADE
);
CREATE TRIGGER IF NOT EXISTS clear_manual_viewing AFTER UPDATE OF visit,closed ON villas
 WHEN NEW.visit IS NOT OLD.visit OR NEW.closed=1
 BEGIN DELETE FROM manual_viewing_agreements WHERE villa=NEW.id; END;
CREATE TABLE IF NOT EXISTS drafts (
 id TEXT PRIMARY KEY, villa TEXT, channel TEXT, purpose TEXT, body TEXT, state TEXT DEFAULT 'draft', stamp TEXT
);
CREATE TABLE IF NOT EXISTS proposals (
 id TEXT PRIMARY KEY, villa TEXT, start TEXT, pin TEXT, state TEXT, event TEXT DEFAULT '', notice TEXT DEFAULT '', detail TEXT DEFAULT ''
);
CREATE VIEW IF NOT EXISTS agreed_viewing_times AS
 SELECT villa,coalesce(min(CASE WHEN julianday(start)>=julianday('now') THEN start END),max(start)) AS start
 FROM proposals WHERE state='confirmed' OR (state='reserved' AND detail='Ранее согласовано в переписке')
 GROUP BY villa;
CREATE TABLE IF NOT EXISTS windows (start TEXT PRIMARY KEY, end TEXT NOT NULL, origin TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS travel (origin TEXT, dest TEXT, minutes INTEGER, PRIMARY KEY(origin,dest));
CREATE TABLE IF NOT EXISTS settings (k TEXT PRIMARY KEY, v TEXT);
CREATE TABLE IF NOT EXISTS activity (n INTEGER PRIMARY KEY, stamp TEXT, agent TEXT, detail TEXT);
CREATE TABLE IF NOT EXISTS sources (url TEXT PRIMARY KEY, title TEXT, mode TEXT, last TEXT DEFAULT '', error TEXT DEFAULT '');
CREATE TABLE IF NOT EXISTS source_villas (
 source_url TEXT REFERENCES sources(url) ON DELETE CASCADE, villa TEXT REFERENCES villas(id) ON DELETE CASCADE,
 PRIMARY KEY(source_url,villa)
);
CREATE TABLE IF NOT EXISTS captures (tab TEXT PRIMARY KEY, channel TEXT, thread TEXT, villa TEXT);
CREATE TABLE IF NOT EXISTS hithouse_posts (
 listing TEXT PRIMARY KEY, original TEXT NOT NULL, post_id TEXT NOT NULL,
 villa TEXT NOT NULL REFERENCES villas(id) ON DELETE CASCADE,
 feed_day TEXT NOT NULL, posted TEXT, first_run TEXT NOT NULL, created_card INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS hithouse_original ON hithouse_posts(post_id);
CREATE INDEX IF NOT EXISTS msg_thread ON messages(channel,thread,stamp);
CREATE TABLE IF NOT EXISTS manual_replies (
 id TEXT PRIMARY KEY REFERENCES drafts(id) ON DELETE CASCADE, expires TEXT NOT NULL,
 observed TEXT DEFAULT '',error TEXT DEFAULT ''
);
CREATE TABLE IF NOT EXISTS note_replies (
 id TEXT PRIMARY KEY, villa TEXT NOT NULL REFERENCES villas(id) ON DELETE CASCADE,
 channel TEXT NOT NULL, thread TEXT NOT NULL, notes TEXT NOT NULL, nonce TEXT NOT NULL,
 run TEXT NOT NULL, stamp TEXT NOT NULL, state TEXT NOT NULL, error TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS browser_outreach (
 id TEXT PRIMARY KEY REFERENCES manual_replies(id) ON DELETE CASCADE, run TEXT NOT NULL, inquiry INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS browser_reply_dispatch (
 id TEXT PRIMARY KEY REFERENCES browser_outreach(id) ON DELETE CASCADE,
 next_attempt TEXT NOT NULL, token TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS chat_refresh (
 id TEXT PRIMARY KEY, started TEXT NOT NULL, whatsapp TEXT DEFAULT '', messenger TEXT DEFAULT '', claimed TEXT DEFAULT ''
);
CREATE TABLE IF NOT EXISTS whatsapp_archive_receipts (
 native_id TEXT PRIMARY KEY, message TEXT UNIQUE REFERENCES messages(id) ON DELETE CASCADE
);
CREATE TABLE IF NOT EXISTS browser_inbox_plan (
 job TEXT NOT NULL REFERENCES chat_refresh(id) ON DELETE CASCADE, run TEXT NOT NULL,
 channel TEXT NOT NULL, targets TEXT NOT NULL, result TEXT NOT NULL DEFAULT '', PRIMARY KEY(job,channel)
);
CREATE TABLE IF NOT EXISTS browser_refresh_messages (job TEXT REFERENCES chat_refresh(id) ON DELETE CASCADE,message TEXT NOT NULL,PRIMARY KEY(job,message));
CREATE TABLE IF NOT EXISTS browser_inbox_checked (
 channel TEXT NOT NULL, thread TEXT NOT NULL, stamp TEXT NOT NULL, PRIMARY KEY(channel,thread)
);
CREATE TABLE IF NOT EXISTS browser_inbox_visits (
 job TEXT REFERENCES chat_refresh(id) ON DELETE CASCADE, channel TEXT, thread TEXT, PRIMARY KEY(job,channel,thread)
);
CREATE TABLE IF NOT EXISTS market_chats (url TEXT PRIMARY KEY, seller TEXT NOT NULL, title TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS channel_checks (
 source_url TEXT PRIMARY KEY REFERENCES sources(url) ON DELETE CASCADE, run TEXT NOT NULL,
 scanned INTEGER NOT NULL, added INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS source_screening (
 day TEXT NOT NULL, source TEXT NOT NULL, title TEXT NOT NULL, item TEXT NOT NULL,
 seen INTEGER NOT NULL DEFAULT 0, result TEXT, PRIMARY KEY(day,source,item)
);
CREATE TABLE IF NOT EXISTS source_screening_totals (
 day TEXT NOT NULL, source TEXT NOT NULL, title TEXT NOT NULL, observed INTEGER NOT NULL,
 PRIMARY KEY(day,source)
);
CREATE TABLE IF NOT EXISTS group_feed_attempts (
 source_url TEXT PRIMARY KEY REFERENCES sources(url) ON DELETE CASCADE,
 stamp TEXT NOT NULL,reason TEXT NOT NULL,observed INTEGER NOT NULL,scanned INTEGER NOT NULL,added INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS group_feed_posts (
 run TEXT NOT NULL, source_url TEXT NOT NULL REFERENCES sources(url) ON DELETE CASCADE,
 post_id TEXT NOT NULL, payload TEXT NOT NULL, done INTEGER NOT NULL DEFAULT 0, added INTEGER NOT NULL DEFAULT 0,
 PRIMARY KEY(run,source_url,post_id)
);
CREATE TABLE IF NOT EXISTS telegram_page_cache (
 url TEXT PRIMARY KEY, expires REAL NOT NULL, html BLOB NOT NULL
);
CREATE TABLE IF NOT EXISTS listing_aliases (
 url TEXT PRIMARY KEY, villa TEXT NOT NULL REFERENCES villas(id) ON DELETE CASCADE
);
CREATE TABLE IF NOT EXISTS listing_maps (
 villa TEXT PRIMARY KEY REFERENCES villas(id) ON DELETE CASCADE, source TEXT NOT NULL, bytes BLOB NOT NULL
);
CREATE TABLE IF NOT EXISTS viewing_confirmations (
 proposal TEXT PRIMARY KEY REFERENCES proposals(id) ON DELETE CASCADE,
 reply TEXT UNIQUE NOT NULL REFERENCES drafts(id) ON DELETE CASCADE
);
CREATE TABLE IF NOT EXISTS visit_contacts (
 proposal TEXT PRIMARY KEY REFERENCES proposals(id) ON DELETE CASCADE,
 channel TEXT, thread TEXT, name TEXT, phone TEXT
);
CREATE TABLE IF NOT EXISTS visit_arrival_windows (
 proposal TEXT PRIMARY KEY REFERENCES proposals(id) ON DELETE CASCADE, end TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS chat_viewing_evidence (
 proposal TEXT PRIMARY KEY REFERENCES proposals(id) ON DELETE CASCADE,
 thread TEXT NOT NULL, message TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS rejections (
 kind TEXT NOT NULL, subject TEXT NOT NULL, villa TEXT NOT NULL REFERENCES villas(id) ON DELETE CASCADE,
 comment TEXT NOT NULL, stamp TEXT NOT NULL, PRIMARY KEY(kind,subject)
);
""" + PHOTO_TABLE

def now():
    return datetime.now(BALI).isoformat(timespec="seconds")

def uid(*parts):
    return hashlib.sha256(json.dumps(parts, ensure_ascii=False, separators=(",",":")).encode()).hexdigest()[:24]

def connect(path):
    db = sqlite3.connect(path, timeout=20)
    db.row_factory = sqlite3.Row
    # Messenger receipts can omit whitespace at the edges of the submitted text.
    db.create_function("receipt_text",1,lambda body: body.strip() if body is not None else None,deterministic=True)
    db.execute("PRAGMA foreign_keys=ON")
    db.execute("PRAGMA journal_mode=WAL")
    db.executescript(SCHEMA)
    legacy_photo_limit=re.compile(r"slot (?:IN \(1,2\)|BETWEEN 1 AND 7)(?=\))")
    photo_schema=db.execute("SELECT sql FROM sqlite_master WHERE name='villa_photos'").fetchone()[0]
    if legacy_photo_limit.search(photo_schema):
        with db:
            db.execute("BEGIN IMMEDIATE")
            schema=db.execute("SELECT sql FROM sqlite_master WHERE name='villa_photos'").fetchone()[0]
            if legacy_photo_limit.search(schema):
                db.execute("ALTER TABLE villa_photos RENAME TO villa_photos_previous")
                db.execute(legacy_photo_limit.sub(f"slot BETWEEN 1 AND {PHOTO_LIMIT}",schema))
                db.execute("INSERT INTO villa_photos SELECT * FROM villa_photos_previous")
                db.execute("DROP TABLE villa_photos_previous")
    if "revision" not in {r[1] for r in db.execute("PRAGMA table_info(villa_photos)")}:
        with db:
            db.execute("BEGIN IMMEDIATE")
            if "revision" not in {r[1] for r in db.execute("PRAGMA table_info(villa_photos)")}:
                db.execute("ALTER TABLE villa_photos ADD COLUMN revision TEXT NOT NULL DEFAULT 'base'")
    if "description" not in [r[1] for r in db.execute("PRAGMA table_info(sources)")]:
        db.execute("ALTER TABLE sources ADD COLUMN description TEXT NOT NULL DEFAULT ''")
    if "requested" not in [r[1] for r in db.execute("PRAGMA table_info(sources)")]:
        db.execute("ALTER TABLE sources ADD COLUMN requested INTEGER NOT NULL DEFAULT 0")
    if "thread" not in [r[1] for r in db.execute("PRAGMA table_info(drafts)")]:
        db.execute("ALTER TABLE drafts ADD COLUMN thread TEXT DEFAULT ''")
    if "manual_at" not in [r[1] for r in db.execute("PRAGMA table_info(villas)")]:
        db.execute("ALTER TABLE villas ADD COLUMN manual_at TEXT DEFAULT ''")
    if "author_description" not in [r[1] for r in db.execute("PRAGMA table_info(villas)")]:
        db.execute("ALTER TABLE villas ADD COLUMN author_description TEXT NOT NULL DEFAULT ''")
    if "personal_note" not in [r[1] for r in db.execute("PRAGMA table_info(villas)")]:
        db.execute("ALTER TABLE villas ADD COLUMN personal_note TEXT NOT NULL DEFAULT ''")
    if "offer_review" not in [r[1] for r in db.execute("PRAGMA table_info(villas)")]:
        db.execute("ALTER TABLE villas ADD COLUMN offer_review TEXT NOT NULL DEFAULT ''")
        db.execute("""UPDATE villas SET offer_review=CASE WHEN closed=1 THEN 'skipped'
            WHEN visit IN ('confirmed','confirmed_existing','reserved','recorded') THEN 'accepted' ELSE 'pending' END
            WHERE alternative=1 OR source LIKE 'Предложение агента%'""")
        db.execute("""UPDATE drafts SET state='superseded' WHERE state IN ('draft','armed')
            AND villa IN (SELECT id FROM villas WHERE offer_review IN ('pending','skipped'))
            AND id NOT IN (SELECT id FROM manual_replies)""")
        db.commit()
    if "lease_term" not in {r[1] for r in db.execute("PRAGMA table_info(search_cards)")}:
        with db:
            db.execute("BEGIN IMMEDIATE")
            if "lease_term" not in {r[1] for r in db.execute("PRAGMA table_info(search_cards)")}:
                db.execute("ALTER TABLE search_cards ADD COLUMN lease_term TEXT NOT NULL DEFAULT ''")
                db.execute("ALTER TABLE search_cards ADD COLUMN annual_idr INTEGER")
                db.execute("ALTER TABLE search_cards ADD COLUMN listed_monthly_idr INTEGER")
                rows=db.execute("""SELECT v.*,c.villa,c.review,c.reason,c.monthly_idr,c.published
                    FROM villas v JOIN search_cards c ON c.villa=v.id""").fetchall()
                for row in rows:
                    update_saved_terms(db,dict(row))
    if "return_to_excluded" not in {r[1] for r in db.execute("PRAGMA table_info(search_cards)")}:
        with db:
            db.execute("BEGIN IMMEDIATE")
            if "return_to_excluded" not in {r[1] for r in db.execute("PRAGMA table_info(search_cards)")}:
                db.execute("ALTER TABLE search_cards ADD COLUMN return_to_excluded INTEGER NOT NULL DEFAULT 0")
    source_intake.initialize(db)
    return db

def setting(db, key, default=""):
    row = db.execute("SELECT v FROM settings WHERE k=?", (key,)).fetchone()
    return row[0] if row else default

def put(db, key, value):
    db.execute("INSERT OR REPLACE INTO settings VALUES(?,?)", (key, str(value)))

def log(db, agent, detail):
    db.execute("INSERT INTO activity(stamp,agent,detail) VALUES(?,?,?)", (now(),agent,detail))

def clean_url(raw):
    parsed = urlsplit((raw or "").strip())
    if parsed.scheme not in ("http","https") or not parsed.hostname:
        return ""
    if parsed.hostname in {"www.facebook.com","m.facebook.com","facebook.com"}:
        match = re.search(r"/(marketplace/item/\d+|share/(?:p/)?[\w-]+|groups/[^/]+/(?:posts|permalink)/\d+)",parsed.path)
        if match:
            return "https://www.facebook.com/"+match[1].strip("/")+"/"
    return urlunsplit((parsed.scheme,parsed.netloc,parsed.path,parsed.query,""))

def phone_key(value):
    return re.sub(r"\D","",value or "")

def telegram_recipient(value):
    direct=re.fullmatch(r"https://web\.telegram\.org/([ak])/#([1-9]\d{0,15})",value or "")
    if direct:return direct[0]
    match=re.fullmatch(r"https://t\.me/([a-z][a-z0-9_]{4,31})/?",value or "",re.I)
    if not match:return ""
    handle=match[1].lower()
    if handle.endswith("bot") or handle in {"hithouseapp","share","proxy","login","iv","socks","joinchat","addstickers"}:return ""
    return "https://t.me/"+handle

def bind(db,channel,thread,villa):
    if channel=="telegram":thread=telegram_recipient(thread)
    if channel not in ("whatsapp","messenger","telegram") or not thread.strip():
        raise ValueError("Нужны канал и ID диалога")
    if channel=="whatsapp" and re.fullmatch(r"[\d\s()+-]+",thread):
        thread=phone_key(thread)
    db.execute("INSERT OR IGNORE INTO threads VALUES(?,?,?)",(channel,thread,villa))
    return thread

def draft(db,villa,purpose,body,key):
    v=db.execute("SELECT * FROM villas WHERE id=?",(villa,)).fetchone()
    if v["offer_review"] in ("pending","skipped","awaiting_details"):return
    channel="whatsapp" if v["phone"] else "messenger"
    address=phone_key(v["phone"]) if v["phone"] else v["url"]
    reply=db.execute("SELECT channel,thread FROM messages WHERE id=?",(key,)).fetchone()
    if reply:channel,address=reply
    db.execute("INSERT OR IGNORE INTO drafts(id,villa,channel,purpose,body,stamp,thread) VALUES(?,?,?,?,?,?,?)",
               (uid(villa,key,purpose),villa,channel,purpose,body,now(),address))

def save_monthly_fees(db,vid,fees):
    if fees is None:return
    if type(fees) is not int or fees<0:raise ValueError("Нужна подтверждённая сумма ежемесячных доплат в IDR")
    db.execute("INSERT INTO monthly_fees VALUES(?,?) ON CONFLICT(villa) DO UPDATE SET extras_idr=excluded.extras_idr",(vid,fees))

def add_villa(db,data,initial=False):
    title=str(data.get("title") or "").strip()
    if not title:
        raise ValueError("Нужно описание виллы")
    url=clean_url(data.get("url"))
    identity=url or data.get("key") or (str(data.get("agent",""))+"|"+str(data.get("ref") or title))
    vid=uid("villa",identity)
    author_description=str(data.get("author_description") or "").strip()
    if db.execute("SELECT 1 FROM villas WHERE id=?",(vid,)).fetchone():
        save_monthly_fees(db,vid,data.get("monthly_extras_idr"))
        if data.get("seller_telegram"):bind(db,"telegram",data["seller_telegram"],vid)
        if author_description:db.execute("UPDATE villas SET author_description=? WHERE id=?",(author_description,vid))
        if initial and setting(db,"search_version")=="2":
            review_candidate(db,vid,data)
        save_photos(db,vid,data.get("photos"))
        return vid
    fields=("phone","beds","price","area","agent","source","note","ref","pin")
    db.execute("""INSERT INTO villas(id,title,url,phone,beds,price,area,agent,source,note,ref,pin,alternative)
                  VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)""",(vid,title,url,*[str(data.get(k) or "") for k in fields],int(bool(data.get("alternative")))))
    save_monthly_fees(db,vid,data.get("monthly_extras_idr"))
    if author_description:db.execute("UPDATE villas SET author_description=? WHERE id=?",(author_description,vid))
    save_photos(db,vid,data.get("photos"))
    if data.get("alternative") or (data.get("source") or "").startswith("Предложение агента"):
        db.execute("UPDATE villas SET offer_review='pending' WHERE id=?",(vid,))
    if data.get("phone"):
        bind(db,"whatsapp",phone_key(data["phone"]),vid)
    if data.get("seller_telegram"):bind(db,"telegram",data["seller_telegram"],vid)
    if url and "facebook.com/" in url:
        bind(db,"messenger",url,vid)
    if initial and not data.get("alternative"):
        if setting(db,"search_version")=="2":review_candidate(db,vid,data)
        else:decide_listing(db,vid,data)
    if initial and not data.get("alternative") and not str(data.get("source") or "").startswith("Предложение агента"):
        source_intake.record(db,vid,now(),data.get("intake_source_url",""),data.get("intake_source_title") or data.get("source"))
    log(db,"Поиск",title[:150])
    return vid

def update_saved_terms(db,item):
    profile=search_profile.criteria(db,for_run=True)
    term,annual=search_profile.rental_terms(item)
    old=item["review"]
    review,reason=old,item["reason"] or ""
    if term and old in ("new","verify") and not item["closed"]:
        review="yearly"
    elif term and old=="excluded":
        # Only reopen exclusions that are specifically about the lease period.
        term_reason=(reason=="Не подходит дата или срок" or bool(search_profile.NO_MONTH.search(reason))
                     or bool(search_profile.ANNUAL_ONLY.search(reason)))
        today=datetime.now(BALI).date()
        available=availability_date(" ".join(item.get(k) or "" for k in ("title","note","author_description")),today)
        posted=search_profile.original_day(dict(published_on=item["published"]),"",today)
        if (term_reason and not item["closed"] and posted and date.fromisoformat(profile["published_from"])<=posted<=today
            and search_profile.matches_area(item["area"] or "",profile["areas"])
            and search_profile.bedroom_group(str(item["beds"])) in profile["bedrooms"]
            and (not available or available<=date.fromisoformat(profile["move_in_by"]))):
            review="yearly"
            reason="" if item["area"] in ("Seseh","Pererenan") else "Уточнить пин и сверить с контуром поиска"
    elif not term and old=="yearly":
        review="verify" if reason else "new"
    db.execute("""UPDATE search_cards SET lease_term=?,annual_idr=?,review=?,reason=?,
        listed_monthly_idr=CASE WHEN ?!='' THEN coalesce(monthly_idr,listed_monthly_idr) ELSE NULL END,
        monthly_idr=CASE WHEN ?!='' THEN NULL ELSE coalesce(monthly_idr,listed_monthly_idr) END WHERE villa=?""",
        (term,annual,review,reason,term,term,item["villa"]))


def review_candidate(db,vid,data):
    today=datetime.now(BALI).date()
    profile=search_profile.criteria(db,for_run=True)
    shared,beds,price,published=search_profile.classify(data,today)
    housing=search_profile.type_of(data,shared)
    term,annual=search_profile.rental_terms(data)
    listed_monthly=data.get("monthly_idr") if term else None
    if term:price=None
    body=" ".join(str(data.get(k) or "") for k in ("title","author_description","note","area"))
    start=availability_date(body,today)
    review,reason="new",""
    area=str(data.get("area") or "")
    default_areas=profile["areas"]==search_profile.DEFAULT_CRITERIA["areas"]
    in_area=search_profile.matches_area(body,profile["areas"]) or (default_areas and re.search(r"сесех|переренан",body,re.I))
    if published and not date.fromisoformat(profile["published_from"])<=published<=today:
        review,reason="excluded","Дата публикации вне периода поиска"
    elif price is not None and (price<=0 or price>profile["monthly_idr"]):
        review,reason="excluded","Цена вне бюджета"
    elif beds.isdigit() and search_profile.bedroom_group(beds) not in profile["bedrooms"]:
        review,reason="excluded","Не подходит число спален"
    elif housing not in profile["housing"]:
        review,reason="excluded","Отдельная квартира" if housing=="apartment" else "Тип жилья вне условий"
    elif start and start>date.fromisoformat(profile["move_in_by"]):
        review,reason="excluded","Не подходит дата или срок"
    elif not default_areas and search_profile.matches_area(area,search_profile.AREAS) and not search_profile.matches_area(area,profile["areas"]) and not data.get("pin"):
        review,reason="excluded","Район вне условий"
    elif not published or not beds.isdigit():
        review,reason="verify","Проверить дату оригинала и число сдаваемых спален"
    elif price is None and not data.get("photos") and not db.execute("SELECT 1 FROM villa_photos WHERE villa=?",(vid,)).fetchone():
        review,reason="verify","Нужны фото или месячная цена"
    elif not data.get("pin") and not in_area:
        review,reason="verify","Нужен пин для проверки контура"
    if term and review in ("new","verify"):review="yearly"
    if db.execute("SELECT 1 FROM villas WHERE id=? AND closed=1",(vid,)).fetchone():
        review,reason="excluded","Закрыто в предыдущем поиске"
    db.execute("""INSERT INTO search_cards(villa,review,published,monthly_idr,shared,reason,source_link,lease_term,annual_idr,listed_monthly_idr)
        VALUES(?,?,?,?,?,?,?,?,?,?) ON CONFLICT(villa) DO UPDATE SET review=excluded.review,
        published=excluded.published,monthly_idr=excluded.monthly_idr,shared=excluded.shared,
        reason=excluded.reason,source_link=excluded.source_link,lease_term=excluded.lease_term,annual_idr=excluded.annual_idr,
        listed_monthly_idr=excluded.listed_monthly_idr
        WHERE search_cards.review IN ('verify','new','yearly','excluded') AND
        (excluded.published IS NOT NULL OR search_cards.published IS NULL)""",
        (vid,review,published.isoformat() if published else None,price,int(shared),reason,data.get("source_link") or "",term,annual,listed_monthly))
    if data.get("area") or beds.isdigit():
        db.execute("UPDATE villas SET area=coalesce(nullif(?,''),area),beds=coalesce(nullif(?,''),beds) WHERE id=?",
            (data.get("area") or "",beds,vid))


def decide_listing(db,vid,data):
    raw=" ".join(str(data.get(k) or "") for k in ("title","note","description"))
    m=re.search(r"\b(\d+)\s*(?:br\b|bed|спаль)",str(data.get("beds") or "")+" "+raw,re.I)
    bedrooms=int(m[1]) if m else (int(data["beds"]) if str(data.get("beds","")).isdigit() else None)
    explicit=re.search(r"\b(yearly only|annual(?:ly)? only|no monthly|not (?:for|available for) monthly|minimum (?:6|six|12|twelve) months|only yearly)\b|только на год",raw,re.I)
    outside=re.search(r"\b(?:ubud|sanur|denpasar city|gianyar)\b",str(data.get("area") or ""),re.I)
    start=availability_date(raw,date.today())
    late=start and start.isoformat()>setting(db,"deadline","2026-12-15")
    if explicit or outside or late or (bedrooms and (bedrooms>4 or bedrooms==4 and not data.get("picked"))):
        db.execute("UPDATE villas SET closed=1,next_step='Не подходит по условиям',dirty=1 WHERE id=?",(vid,))
        return
    known_area=re.search(r"\b(badung|canggu|pererenan|seseh|munggu|cemagi|kerobokan|berawa|umalas|ungasan|pecatu|jimbaran|batu bolong|mengwi|seminyak)\b",raw+" "+str(data.get("area","")),re.I)
    known_area=known_area or re.search(r"переренан|мунггу|чанггу|сесех|бадунг|чемаги|керобокан",raw,re.I)
    if not data.get("picked") and (not known_area or not bedrooms or not re.search(r"villa|вилл",raw,re.I)):
        db.execute("UPDATE villas SET next_step='Проверить район, тип жилья или спальни' WHERE id=?",(vid,))
        return
    if data.get("contact_mode","draft")=="review":
        db.execute("UPDATE villas SET next_step='На отборе' WHERE id=?",(vid,))
        return
    first_draft(db,vid)

def first_draft(db,vid):
    v=db.execute("SELECT * FROM villas WHERE id=?",(vid,)).fetchone()
    if not v or v["closed"]: raise ValueError("Объект закрыт или отсутствует")
    card=db.execute("SELECT * FROM search_cards WHERE villa=?",(vid,)).fetchone()
    if card:
        if card["review"] not in ("new","thinking","yearly","contacted"):raise ValueError("Карточка недоступна для обращения")
        draft(db,vid,"Первое обращение",search_profile.first_message(v,card["shared"],card["monthly_idr"],card["lease_term"]),"first")
        return
    if v["offer_review"] in ("pending","skipped","awaiting_details"):raise ValueError("Сначала выбери предложение риелтора")
    desc=v["ref"] or v["title"][:120]
    draft(db,vid,"Первое обращение","Hi! I'm interested in "+desc+". "+(v["url"]+" " if v["url"] else "")+
          "When could we move in, and could we rent the whole villa for two months with the option to extend? When could we view it?","first")
    db.execute("UPDATE villas SET next_step='Подготовлен черновик',dirty=1 WHERE id=?",(vid,))

def import_sheet(db,rows,colors=None):
    added=0
    for i,row in enumerate(rows[1:],2):
        r=(list(row)+[""]*8)[:8]
        if not any(str(x).strip() for x in r[:4]): continue
        url=clean_url(r[0]); desc=r[3] or r[0] or "Вилла"
        stable=uid("sheet",r[3],r[6],r[2]) if not url else url
        existing=db.execute("SELECT * FROM villas WHERE id=?",(uid("villa",stable),)).fetchone()
        vid=add_villa(db,dict(title=desc[:170],url=url,key=stable,phone=r[7],beds=r[1],price=r[2],note=r[3],source=r[6]))
        db.execute("UPDATE villas SET sheetrow=?,sheet_status=?,sheet_phone=? WHERE id=?",(i,r[5],r[7],vid))
        if existing: continue
        color=(colors or {}).get(str(i),"unknown")
        closed=color=="unavailable" or bool(re.search("мы отказ|мы отменили",r[5],re.I))
        visit="cancelled" if re.search("мы отказ|мы отменили",r[5],re.I) else "none"
        db.execute("UPDATE villas SET available=?,closed=?,visit=?,next_step=? WHERE id=?",(color,int(closed),visit,r[5],vid))
        added+=1
    return added

def availability_date(body,base):
    m=re.search(r"(?:available|ready|free|move.in)(?:\s+(?:again|from|on|only|after|starting|the|is))*\s+(\d{1,2})\s*(?:st|nd|rd|th)?\s*(dec(?:ember)?|jan(?:uary)?|nov(?:ember)?)\b",body,re.I)
    if not m:
        m=re.search(r"(?:available|ready|free|move.in)(?:\s+(?:again|from|on|only|after|starting|is))*\s+(dec(?:ember)?|jan(?:uary)?|nov(?:ember)?)\s+(\d{1,2})",body,re.I)
        if not m: return None
        month,day=m[1],m[2]
    else: day,month=m[1],m[2]
    mo={"dec":12,"jan":1,"nov":11}[month[:3].lower()]
    try: return date(base.year+(base.month==12 and mo==1),mo,int(day))
    except ValueError: return None

def invalidate(db,vid,why):
    put(db,"pending_time:"+vid,"")
    db.execute("UPDATE proposals SET state='revoked',detail=? WHERE villa=? AND state IN ('offered','reserved','calendar_pending','recorded','confirmed')",(why,vid))
    db.execute("UPDATE drafts SET state='superseded' WHERE villa=? AND state IN ('armed','draft')",(vid,))

def change(db,vid,action,available=None,visit=None,closed=None):
    if available=="unsuitable" and db.execute("UPDATE search_cards SET review='rejected' WHERE villa=?",(vid,)).rowcount:
        available=None
    vals={k:v for k,v in {"available":available,"visit":visit,"closed":closed,"next_step":action,"dirty":1}.items() if v is not None}
    db.execute("UPDATE villas SET "+",".join(k+"=?" for k in vals)+" WHERE id=?",(*vals.values(),vid))

def mark_rented(db,vid):
    invalidate(db,vid,RENTED_STATUS)
    change(db,vid,RENTED_STATUS,available="unavailable",visit="cancelled",closed=1)
    db.execute("UPDATE search_cards SET review='rejected' WHERE villa=?",(vid,))
    db.execute("UPDATE drafts SET state='superseded' WHERE villa=? AND state IN ('queued','login_wait')",(vid,))

def confirmed_by_receipt(db,reply):
    row=db.execute("""SELECT p.id,p.villa FROM viewing_confirmations c JOIN proposals p ON p.id=c.proposal
        WHERE c.reply=? AND p.state='reserved'""",(reply,)).fetchone()
    if row:
        db.execute("UPDATE proposals SET state='confirmed',detail='Подтверждено в переписке' WHERE id=?",(row["id"],))
        change(db,row["villa"],"Встреча подтверждена в переписке",visit="confirmed")


def visit_contact(db,pid,vid,channel,thread,name="",phone=""):
    if channel not in ("whatsapp","messenger","telegram"):return
    v=db.execute("SELECT agent,phone,source FROM villas WHERE id=?",(vid,)).fetchone()
    if not name:
        name=v["agent"] or (v["source"].rsplit(" · ",1)[1] if " · " in (v["source"] or "") else "")
    phone_from_thread=thread if re.fullmatch(r"[+\d ()-]{7,25}",thread) else ""
    phone=phone or (v["phone"] if not phone_from_thread or phone_key(v["phone"])==phone_key(phone_from_thread) else "+"+phone_key(phone_from_thread))
    name=name or (thread if not phone_from_thread and not thread.startswith("http") else "")
    db.execute("INSERT OR REPLACE INTO visit_contacts VALUES(?,?,?,?,?)",(pid,channel,thread,name,phone))

def proposal(db,vid,start,pin,message=None,channel="",thread=""):
    v=db.execute("SELECT * FROM villas WHERE id=?",(vid,)).fetchone()
    if not v or v["closed"]: raise ValueError("Вилла закрыта")
    dt=datetime.fromisoformat(start)
    if dt.tzinfo is None: raise ValueError("Укажите часовой пояс Бали")
    start=dt.astimezone(BALI).isoformat(timespec="minutes")
    if not pin: raise ValueError("Нужна точка встречи")
    same=db.execute("SELECT id FROM proposals WHERE villa=? AND start=? AND pin=? AND state IN ('offered','reserved','calendar_pending','recorded','confirmed')",(vid,start,pin)).fetchone()
    if same:pid=same[0]
    else:
        invalidate(db,vid,"Новое предложение")
        pid=uid(vid,start,pin,now(),db.execute("SELECT count(*) FROM proposals").fetchone()[0])
        db.execute("INSERT INTO proposals(id,villa,start,pin,state) VALUES(?,?,?,?,'offered')",(pid,vid,start,pin))
    origin=db.execute("SELECT channel,thread FROM messages WHERE id=? AND villa=?",(message,vid)).fetchone() if message else None
    if origin:channel,thread=origin
    visit_contact(db,pid,vid,channel,thread)
    if same:return pid
    change(db,vid,"Согласовать в Telegram",visit="offered")
    log(db,"Согласование","Предложен просмотр "+start)
    return pid

def slot_from(body,stamp):
    # Ranges, alternatives and open-ended hours require clarification.
    if re.search(r"\b(after|before|around|between|or|maybe)\b|\d\s*[-–]\s*\d",body,re.I): return None
    base=datetime.fromisoformat(stamp).astimezone(BALI)
    day=None
    if re.search(r"\btomorrow\b",body,re.I): day=base.date()+timedelta(days=1)
    elif re.search(r"\btoday\b",body,re.I): day=base.date()
    else:
        m=re.search(r"\b(20\d{2}-\d\d-\d\d)\b",body)
        if m:
            try: day=date.fromisoformat(m[1])
            except ValueError: return None
    m=re.search(r"\b(?:at\s+)?(\d{1,2})[:.](\d{2})\s*(am|pm)?\b|\b(?:at\s+)?(\d{1,2})\s*(am|pm)\b",body,re.I)
    if not m or not day: return None
    hr=int(m[1] or m[4]); minute=int(m[2] or 0); mer=(m[3] or m[5] or "").lower()
    if mer and not 1<=hr<=12: return None
    hr=hr%12+(12 if mer=="pm" else 0) if mer else hr
    if hr>23 or minute>59:return None
    return datetime.combine(day,time(hr,minute),BALI).isoformat(timespec="minutes")

def match_villa(db,channel,thread,text,explicit=None):
    candidates=db.execute("SELECT v.* FROM threads t JOIN villas v ON v.id=t.villa WHERE t.channel=? AND t.thread=?",(channel,thread)).fetchall()
    if explicit and explicit in {c["id"] for c in candidates}: return explicit
    hits=[]
    for c in candidates:
        url=c["url"] or ""; ref=c["ref"] or ""
        token=re.search(r"/(?:item|p)/([\w-]+)/?$",url)
        if (url and url in text) or (token and re.search(r"(?<!\w)"+re.escape(token[1])+r"(?!\w)",text)) or (ref and re.search(r"\b"+re.escape(ref)+r"\b",text,re.I)):
            hits.append(c["id"])
    if len(hits)==1:return hits[0]
    return candidates[0]["id"] if len(candidates)==1 else None

def confirms_rented(body,stamp,deadline):
    low=body.lower()
    if re.search(r"\b(?:if|maybe|might|not (?:yet )?(?:already )?(?:rented|leased)|you (?:already )?rented)\b",low):return False
    if not re.search(r"\b(?:(?:already|just) (?:rented|leased)|(?:rented|leased) (?:out|until|through)|(?:it(?:['’]s| is| has been)|(?:this|the) (?:villa|room|house)(?: is| has been)?) (?:rented|leased)|(?:уже )?сдан[ао])\b|^\s*(?:rented|leased)[.!\s🙏]*$",low):return False
    if re.search(r"\b(?:another|other|different) (?:villa|house|room|property)[^.!?\n]{0,30}(?:rented|leased)",low) or "?" in low:
        return False
    base=datetime.fromisoformat(stamp).astimezone(BALI).date()
    release=availability_date(low,base)
    if release is None and re.search(r"\b(?:until|through)\b",low):
        release=availability_date(re.sub(r"\b(?:until|through)\b","available from",low),base)
        if release is None:return False
    return release is None or release.isoformat()>deadline

def rental_reply_target(db,channel,thread,stamp,body):
    if not confirms_rented(body,stamp,setting(db,"deadline","2026-12-17")):return None
    # A shared chat is safe to resolve only when all recent property messages
    # in that conversation concern one villa and that villa is still in review.
    candidates={r[0] for r in db.execute("""SELECT DISTINCT villa FROM messages
        WHERE channel=? AND thread=? AND direction='out' AND villa IS NOT NULL
        AND julianday(stamp) BETWEEN julianday(?)-1 AND julianday(?)""",(channel,thread,stamp,stamp))}
    if len(candidates)!=1:return None
    vid=candidates.pop()
    return vid if db.execute("""SELECT 1 FROM threads t JOIN search_cards c ON c.villa=t.villa
        WHERE t.channel=? AND t.thread=? AND t.villa=? AND c.review='contacted'""",(channel,thread,vid)).fetchone() else None

def confirms_viewing(body):
    invitation=re.search(r"\b(?:would you like|do you want|are you (?:free|available)|when (?:can|could|would) you|you (?:can|may)|(?:we|i) can)\b[^.!?\n]{0,55}\b(?:visit|viewing|view (?:it|the (?:villa|house))|see (?:it|the (?:villa|house))|show (?:you|the villa))\b|\b(?:come (?:for a viewing|to (?:view|visit))|welcome to (?:visit|view))\b",body,re.I)
    caveat=re.search(r"\b(?:not available|unavailable|rented|booked|sold|another|alternative|other (?:villa|house|place)|yearly only|if|might|maybe|check with|ask the owner|waiting for|photos?|videos?|virtual tour)\b",body,re.I)
    return bool(invitation and not caveat)

def gives_property_location(body):
    caveat=r"\b(?:unavailable|not available|not sure|not yet|cannot confirm|can't confirm|fully booked|rented|sold|another|alternative|other (?:villa|house|place)|only yearly|yearly only|maybe|might|check with|ask the owner|waiting for)\b"
    if re.search(caveat,body,re.I):return False
    if re.fullmatch(r"(?:it(?:['’]s| is)|the (?:villa|studio|house) is) (?:located )?here[.!\s]*",body.strip(),re.I):return True
    mapped=re.search(r"https?://(?:maps\.app\.goo\.gl/|maps\.google\.com/|(?:www\.)?google\.com/maps/|goo\.gl/maps/)\S+|\[Геопозиция\]\s*-?\d+\.\d+,\s*-?\d+\.\d+",body,re.I)
    if mapped and not re.search(r"\b(?:office|my home|meeting point|where are you|is this|do you mean)\b",body,re.I):
        return True
    return bool(re.search(r"\b(?:the |our |this )?(?:villa|property|studio|house|place) (?:is (?:located )?|is situated )(?:here\b|(?:at|in|on|near)\s+\w+)|\b(?:located|villa location|the address is)\s+(?:in |at |on )?(?:seseh|pererenan|cemagi|munggu|jl\.?|jalan)\b",body,re.I) and "?" not in body)

def apply_viewing_availability(db,vid,body,stamp):
    if not confirms_viewing(body):
        if not gives_property_location(body):return False
        # A pin is a signal only in an established inquiry about this villa.
        inquiry=db.execute("""SELECT max(d.stamp) FROM drafts d JOIN messages m ON m.villa=d.villa
            AND m.channel=d.channel AND m.thread=d.thread AND m.direction='in'
            AND m.stamp=? AND m.body=? WHERE d.villa=? AND d.state='sent' AND d.stamp<=?
            AND (EXISTS(SELECT 1 FROM browser_outreach b WHERE b.id=d.id AND b.inquiry=1)
                 OR (d.body LIKE '%two full months%' AND d.body LIKE '%available%'))""",
            (stamp,body,vid,stamp)).fetchone()[0]
        if not inquiry:return False
        prior=db.execute("""SELECT body FROM messages WHERE villa=? AND direction='in' AND stamp BETWEEN ? AND ?
            ORDER BY stamp DESC,rowid DESC LIMIT 8""",(vid,inquiry,stamp))
        if any(re.search(r"\b(?:not available|unavailable|sold|fully booked|already rented|minimum (?:stay(?: is)?|term(?: is)?) (?:[3-9]|three|six)|yearly only|only yearly|if (?:it|the villa) is (?:still )?available)\b",m[0],re.I) for m in prior):return False
    day=availability_date(body,datetime.fromisoformat(stamp).date())
    if day and day.isoformat()>setting(db,"deadline","2026-12-17"):return False
    newer=db.execute("SELECT body FROM messages WHERE villa=? AND direction='in' AND stamp>?",(vid,stamp))
    if any(not re.fullmatch(r"(?:https?://(?:maps\.app\.goo\.gl|maps\.google\.com|(?:www\.)?google\.com/maps)/\S+|\[Геопозиция\].*)",r[0].strip(),re.I) for r in newer):return False
    return bool(db.execute("""UPDATE villas SET available='available',dirty=1 WHERE id=? AND available='unknown'
        AND coalesce(manual_at,'')<? AND closed=0 AND alternative=0 AND EXISTS
        (SELECT 1 FROM search_cards WHERE villa=? AND review='contacted')""",(vid,stamp,vid)).rowcount)

def incoming_offer(db,channel,thread,vid,key,body):
    """Identify a new property in a known agent conversation, including closed originals."""
    rows=db.execute("""SELECT v.* FROM villas v JOIN threads t ON v.id=t.villa
                       WHERE t.channel=? AND t.thread=?""",(channel,thread)).fetchall()
    if not rows:return vid
    urls=[clean_url(u.rstrip('.,)')) for u in re.findall(r"https?://[^\s<>]+",body)
          if re.search(r"(?:facebook\.com/(?:marketplace/item|share|groups)/|instagram\.com/(?:p|reel)/)",u,re.I)]
    urls=list(dict.fromkeys(urls))
    alternative=re.search(r"\b(?:another|other|alternative|different|new option|also have)\b.{0,72}\b(?:villa|property|option|listing|bedroom)|\b(?:villa|option)\s+instead\b",body,re.I|re.S)
    invitation=re.search(r"\b(?:would you like|you['’]d like|you would like|do you want|interested|want)\b.{0,45}\b(?:visit|see|view|viewing)\b|\b(?:villa|property)\s+can be (?:visited|viewed)\b",body,re.I|re.S)
    details=bool(re.search(r"(?:\d\s*[- ]?(?:bedrooms?|BR)\b|\bvilla\b.{0,50}\bfor (?:rent|lease))",body,re.I) and re.search(r"monthly|per month|/month|IDR|million|\bmill?\b",body,re.I))
    named=re.search(r"\b[Vv]illa ([A-Z][a-z]{2,}(?: [A-Z][a-z]{2,})?)\b",body)
    named_villa=next((v for v in rows if named and named[0].casefold() in v["title"].casefold()),None)
    if named_villa and not urls:vid=named_villa["id"]
    original=next((v for v in rows if v["id"]==vid),None)
    new_description=details and (not original or original["closed"])
    new_invitation=invitation and (not original or (named and not named_villa))
    if original and alternative and db.execute("SELECT 1 FROM search_cards WHERE villa=? AND review='contacted'",(vid,)).fetchone():
        return vid
    if urls or alternative or new_description or new_invitation:
        parent=next((v for v in rows if v["id"]==vid),rows[0])
        targets=[]
        for url in urls or [""]:
            known=next((v for v in rows if url and v["url"]==url),None)
            if known:targets.append(known["id"]);continue
            subject=next((line.strip() for line in body.splitlines() if line.strip() and not line.strip().startswith("http")),"Предложение от "+(parent["agent"] or parent["source"] or thread))
            new=add_villa(db,dict(title=subject[:140],key=key,url=url,phone=("+"+thread if channel=="whatsapp" and thread.isdigit() else ""),
                                  agent=parent["agent"],source="Предложение агента · "+(parent["source"] or channel),note=body,alternative=True))
            if not url and alternative and not named and not re.search(r"\d|pererenan|seseh|munggu|cemagi|padonan|berawa|canggu",body,re.I):
                db.execute("UPDATE villas SET offer_review='awaiting_details' WHERE id=? AND offer_review='pending'",(new,))
            bind(db,channel,thread,new)
            targets.append(new)
        return targets[0]
    if (invitation or confirms_viewing(body)) and vid:
        db.execute("""UPDATE villas SET offer_review='pending' WHERE id=? AND offer_review='' AND closed=0
                      AND visit NOT IN ('confirmed','confirmed_existing','reserved','recorded')""",(vid,))
    return vid

def reconcile_manual_sends(db,message=None):
    """Match a real outgoing bubble to the latest identical attempt in its villa and chat."""
    rows=db.execute("""SELECT d.id,m.id FROM drafts d JOIN manual_replies r ON r.id=d.id
        JOIN messages m ON m.channel=d.channel AND m.thread=d.thread AND m.villa=d.villa
        WHERE m.direction='out' AND m.body=receipt_text(d.body) AND m.stamp>=d.stamp
        AND (? IS NULL OR m.id=?) AND r.observed=''
        AND d.state IN ('failed','expired','queued','armed','login_wait','uncertain')
        AND NOT EXISTS (SELECT 1 FROM manual_replies used WHERE used.observed=m.id)
        AND d.id=(SELECT last.id FROM drafts last JOIN manual_replies attempt ON attempt.id=last.id
            WHERE last.channel=m.channel AND last.thread=m.thread AND last.villa=m.villa
            AND receipt_text(last.body)=m.body AND last.stamp<=m.stamp ORDER BY last.stamp DESC,last.rowid DESC LIMIT 1)
        ORDER BY m.stamp,m.rowid""",(message,message)).fetchall()
    for draft_id,receipt in rows:
        if db.execute("UPDATE manual_replies SET observed=? WHERE id=? AND observed=''",(receipt,draft_id)).rowcount:
            db.execute("UPDATE drafts SET state='sent' WHERE id=?",(draft_id,))
            confirmed_by_receipt(db,draft_id)

def ingest(db,m,history=False):
    key=_ingest(db,m,history)
    if key and m["direction"] in ("in","out"):
        from chat_viewings import reconcile_chat_viewings
        row=db.execute("SELECT thread,villa FROM messages WHERE id=?",(key,)).fetchone()
        if row and row["villa"]:
            reconcile_chat_viewings(db,channel=m["channel"],thread=row["thread"])
    return key

def _ingest(db,m,history=False):
    channel=m["channel"]; thread=m["thread"].strip()
    if channel not in ("messenger","whatsapp","telegram") or m["direction"] not in ("in","out","unknown"): raise ValueError("Неизвестный канал или направление")
    if channel=="whatsapp" and re.fullmatch(r"[\d\s()+-]+",thread): thread=phone_key(thread)
    stamp=datetime.fromisoformat(m["stamp"].replace("Z","+00:00"))
    if stamp.tzinfo is None: raise ValueError("Время сообщения должно содержать часовой пояс")
    stamp=stamp.astimezone(BALI).isoformat(timespec="seconds")
    cutoff=setting(db,"fresh_search_from")
    if cutoff and stamp<cutoff:return
    body=m["body"].strip()
    if not body:return
    key=uid(channel,thread,m.get("external_id") or (stamp,m["direction"],body))
    if channel=="whatsapp" and str(m.get("external_id","")).startswith("wa:"):
        if db.execute("SELECT 1 FROM whatsapp_archive_receipts WHERE native_id=?",(key,)).fetchone():return
        # Preserve the browser message ID and downstream decisions when the archive
        # later supplies the same bubble with a platform ID and second precision.
        minute=stamp[:16]+":00"+stamp[19:]
        browser_key=uid(channel,thread,(minute,m["direction"],body))
        if db.execute("""SELECT 1 FROM messages WHERE id=? AND NOT EXISTS
            (SELECT 1 FROM whatsapp_archive_receipts WHERE message=?)""",(browser_key,browser_key)).fetchone():
            db.execute("INSERT INTO whatsapp_archive_receipts VALUES(?,?)",(key,browser_key))
            db.execute("UPDATE messages SET stamp=? WHERE id=?",(stamp,browser_key))
            return
    old=db.execute("SELECT * FROM messages WHERE id=?",(key,)).fetchone()
    if old and old["body"]==body:return
    if old and channel=="whatsapp" and old["body"]=="[Геопозиция]" and body.startswith("[Геопозиция] "):
        db.execute("UPDATE messages SET body=? WHERE id=?",(body,key))
        return
    if not old and channel=="whatsapp" and not str(m.get("external_id","")).startswith("wa:") and db.execute("""SELECT 1 FROM messages
        WHERE channel=? AND thread=? AND direction=? AND body=? AND stamp=?""",(channel,thread,m["direction"],body,stamp)).fetchone():return
    vid=match_villa(db,channel,thread,body+" "+str(m.get("quote","")),m.get("villa"))
    if not history and m["direction"]=="in":
        vid=vid or rental_reply_target(db,channel,thread,stamp,body)
        vid=incoming_offer(db,channel,thread,vid,key,body)
    db.execute("""INSERT INTO messages(id,channel,thread,villa,stamp,direction,body) VALUES(?,?,?,?,?,?,?)
                 ON CONFLICT(id) DO UPDATE SET body=excluded.body,villa=excluded.villa,revision=messages.revision+1""",(key,channel,thread,vid,stamp,m["direction"],body))
    log(db,"Переписка","Получена реплика" if vid else "Требуется привязка реплики к вилле")
    if m["direction"]=="out":
        match=db.execute("""SELECT d.id,d.villa FROM manual_replies r JOIN drafts d ON r.id=d.id
          WHERE d.channel=? AND d.thread=? AND receipt_text(d.body)=? AND r.observed='' AND d.state IN ('inflight','sent','uncertain')
          AND julianday(?) BETWEEN julianday(d.stamp)-1./86400 AND julianday(r.expires)+2./1440
          ORDER BY d.stamp LIMIT 1""",(channel,thread,body,stamp)).fetchone()
        if match:
            db.execute("UPDATE manual_replies SET observed=? WHERE id=?",(key,match["id"]))
            db.execute("UPDATE drafts SET state='sent' WHERE id=?",(match["id"],))
            db.execute("UPDATE messages SET villa=? WHERE id=?",(match["villa"],key))
            vid=match["villa"]
            confirmed_by_receipt(db,match["id"])
        elif not str(m.get("external_id","")).startswith("panel-observed:"):
            reconcile_manual_sends(db,key)
    if history or re.fullmatch(r'\[[^\]]{1,20}\]',body):return key
    if vid and db.execute("""SELECT 1 FROM villas v LEFT JOIN search_cards c ON c.villa=v.id
        WHERE v.id=? AND (v.manual_at>=? OR v.available='unsuitable' OR c.review='rejected')""",(vid,stamp)).fetchone():return key
    if not vid and m["direction"]=="in":
        db.execute("""INSERT OR IGNORE INTO drafts(id,channel,thread,purpose,body,stamp)
                      VALUES(?,?,?,'Уточнить объект',?,?)""",(uid(key,"clarify"),channel,thread,
                      "Which villa did you mean? Could you share the listing link, reference or a photo?",now()))
    if vid and m["direction"]!="unknown":
        if m["direction"]=="in":
            apply_viewing_availability(db,vid,body,stamp)
            db.execute("UPDATE drafts SET state='superseded' WHERE villa=? AND state='armed'",(vid,))
        latest=db.execute("SELECT max(stamp) FROM messages WHERE villa=?",(vid,)).fetchone()[0]
        if stamp>=latest:
            if old:
                invalidate(db,vid,"Риелтор изменил сообщение")
                change(db,vid,"Проверить изменённое сообщение",visit="review")
            negotiate(db,vid,key,body,stamp,m["direction"])
    return key

def negotiate(db,vid,key,body,stamp,direction):
    v=db.execute("SELECT * FROM villas WHERE id=?",(vid,)).fetchone()
    low=body.lower()
    passed=re.search(r"\b(?:i|we)(?:['’]ll| will| have decided to| decided to) pass\b|\bnot (?:a good fit|suitable) for us\b",low)
    cancel=passed or re.search(r"cancel (?:our |the )?(?:viewing|visit|appointment)|won.t (?:be able to )?come|decided to pass",low)
    if direction=="out":
        if cancel:
            invalidate(db,vid,"Отказ пользователя"); change(db,vid,"Мы отказались от виллы" if passed else "Просмотр отменён пользователем",available="unsuitable" if passed else None,visit="cancelled",closed=1)
        else:
            db.execute("UPDATE drafts SET state='superseded' WHERE villa=? AND state IN ('armed','draft')",(vid,))
        return
    selected=db.execute("SELECT 1 FROM search_cards WHERE villa=? AND review='contacted'",(vid,)).fetchone()
    rented=confirms_rented(body,stamp,setting(db,"deadline","2026-12-17"))
    if selected and re.search(r"\b(?:another|other|different|alternative) (?:villa|house|property|option|place)s?\b",low):
        unavailable=bool(re.search(r"already rented|just rented|rented out|fully booked|not available|unavailable",low))
        if rented:
            mark_rented(db,vid)
        elif unavailable:
            invalidate(db,vid,"Объект недоступен")
            change(db,vid,"Автор предложил замену",available="unavailable",closed=1)
        route=db.execute("SELECT channel,thread FROM messages WHERE id=?",(key,)).fetchone()
        already=db.execute("SELECT 1 FROM drafts WHERE villa=? AND purpose='Отказ от замены' AND thread=?",(vid,route["thread"])).fetchone()
        if not already:
            text="Thanks for offering! We were interested in this particular place, so we’ll pass on the other options for now. I’ll be in touch if our plans change."
            if route["channel"]=="telegram" and search_profile.russian_telegram_post(v):
                text="Спасибо за предложение! Нас интересовала именно эта вилла. Если планы изменятся, я напишу."
            if (unavailable or v["available"]=="unavailable") and setting(db,"paused")=="0":
                from inbox import queue_reply
                out=queue_reply(db,vid,route["channel"],route["thread"],text,uid("decline-alternative",vid,route["channel"],route["thread"]))
                db.execute("UPDATE drafts SET purpose='Отказ от замены' WHERE id=?",(out,))
            else:
                draft(db,vid,"Отказ от замены",text,key)
        return
    if rented:
        mark_rented(db,vid)
        return
    if v["closed"]: return
    # "Not available now, but free from December 11" is a conditional answer.
    temporary=re.search(r"\b(?:until|through|except|but|from|starting)\b",low)
    if temporary and re.search(r"not available|booked|rented",low):
        limit=availability_date(body,datetime.fromisoformat(stamp).date())
        if not limit or limit.isoformat()<=setting(db,"deadline","2026-12-15"):
            change(db,vid,"Уточнить точную дату освобождения")
            draft(db,vid,"Уточнить доступность","What is the earliest date the whole villa would be ready for us to move in?",key)
            return
    if re.search(r"\b(sold out|fully booked|not available|unavailable|for sale (?:only|right now))\b|^sold[.! 🙏]*$",low) and "?" not in body and not re.search(r"\b(not sold|if |maybe|other villa|another villa)\b",low):
        invalidate(db,vid,"Объект недоступен"); change(db,vid,"Вилла недоступна",available="unavailable",visit="cancelled",closed=1);return
    date_available=availability_date(body,datetime.fromisoformat(stamp).date())
    if date_available and date_available.isoformat()>setting(db,"deadline","2026-12-15"):
        invalidate(db,vid,"Поздний заезд"); change(db,vid,"Заезд с "+date_available.isoformat(),available="unavailable",visit="cancelled",closed=1);return
    firm=bool(re.search(r"\b(currently available|available (?:right )?now|ready (?:right )?now|free now|from now we ready)\b|^yes[,!\s]+(?:(?:it(?:['’]s| is)|the villa is) )?available[.!\s]*$",low)) and "?" not in body and not re.search(r"\b(not|maybe|sorry)\b",low)
    if firm:change(db,vid,"Уточнить время просмотра",available="available")
    if re.search(r"\b(keys?|owner|staff)\b",low) and re.search(r"\b(check|checking|confirm|wait|ask|waiting)\b",low):
        invalidate(db,vid,"Ждём подтверждения");change(db,vid,"Ждём подтверждения владельца или ключей",visit="waiting");return
    maps=re.search(r"https?://(?:maps\.app\.goo\.gl/|maps\.google\.com/|(?:www\.)?google\.com/maps/)\S+",body)
    if maps:db.execute("UPDATE villas SET pin=? WHERE id=?",(maps[0].rstrip(".,)"),vid))
    pin=(maps[0].rstrip(".,)") if maps else v["pin"])
    slot=slot_from(body,stamp)
    if slot and re.search(r"\b(come|visit|view|viewing|show|meet|appointment|tomorrow at|today at)\b",low):
        if pin:proposal(db,vid,slot,pin,message=key)
        else:
            put(db,"pending_origin:"+vid,key)
            put(db,"pending_time:"+vid,slot); draft(db,vid,"Точка встречи","Could you send the map pin for the villa entrance, please?",key)
            change(db,vid,"Предложено время. Ждёт твоего решения" if v["offer_review"]=="pending" else "Запросить точку входа",visit="waiting")
        return
    if maps and setting(db,"pending_time:"+vid):
        proposal(db,vid,setting(db,"pending_time:"+vid),pin,message=setting(db,"pending_origin:"+vid) or key);put(db,"pending_time:"+vid,"");return
    if v["offer_review"] in ("pending","skipped","awaiting_details"):
        if firm:change(db,vid,"Свободна. Ждёт твоего решения",available="available")
        return
    if re.search(r"how (?:long|many months)|rental period|length of (?:your )?stay",low):
        draft(db,vid,"Срок","We’re looking to stay for up to two months, with the option to extend.",key)
        change(db,vid,"Подготовлен ответ про срок");return
    if re.search(r"when.*(?:move|check.?in|arriv)|move.in date",low):
        draft(db,vid,"Заезд","We can move in now. Our latest move-in date is "+setting(db,"deadline","2026-12-17")+".",key)
        change(db,vid,"Подготовлен ответ про заезд");return
    if re.search(r"\b(viewing|visit|after \d|come tomorrow)\b",low):
        draft(db,vid,"Уточнить просмотр","What exact time would work for a viewing, and could you share the entrance pin?",key)
        change(db,vid,"Уточнить время просмотра",visit="waiting");return
    if not firm and not maps and not v["next_step"] and v['visit'] not in ('offered','confirmed','confirmed_existing','reserved','recorded'):
        change(db,vid,"Разобрать ответ в переписке")

