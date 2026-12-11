"""Read-only sources and explicit Google Sheets reconciliation."""
import ipaddress
import json
import re
import socket
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timezone, timedelta
from html.parser import HTMLParser

from core import BALI, add_villa, bind, clean_url, decide_listing, import_sheet, ingest, log, now, phone_key, setting, uid
from gallery import image_url
from telegram_sources import (GroupPreviewRequired, WEB_PENDING, channel_handle, ordinary_channel,
                              read_channel, read_group_posts, telegram_read)
from search_profile import criteria, publication_allowed

class Plain(HTMLParser):
    def __init__(self):super().__init__();self.parts=[]
    def handle_data(self,data):self.parts.append(data)

def plain(value):
    p=Plain();p.feed(str(value));return " ".join(" ".join(p.parts).split())

def feed_photos(url,candidates):
    photos=[]
    for value in candidates:
        src=value.get("url") if isinstance(value,dict) else value
        if image_url(src) and all(p["url"]!=src for p in photos):
            photos.append({"url":src,"source":url})
            if len(photos)==7:break
    return photos

def public_url(url):
    p=urllib.parse.urlsplit(url)
    if p.scheme!="https" or not p.hostname or p.username or p.password or p.port not in (None,443):
        raise ValueError("Источник должен иметь публичный HTTPS URL")
    ips=socket.getaddrinfo(p.hostname,443,type=socket.SOCK_STREAM)
    if not ips or not all(ipaddress.ip_address(x[4][0]).is_global for x in ips):
        raise ValueError("Требуется публичный адрес источника")
    return url

class SafeRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self,req,fp,code,msg,headers,newurl):
        public_url(newurl)
        return super().redirect_request(req,fp,code,msg,headers,newurl)

class ListingsPage(HTMLParser):
    """Read listing links and publisher-provided previews on a public page."""
    def __init__(self,url):
        super().__init__()
        self.url=url
        self.meta={};self.links={};self.feeds=[];self.parts=[];self.anchor=None;self.heading=False
    def handle_starttag(self,tag,attrs):
        a=dict(attrs)
        if tag=="meta":self.meta[a.get("property") or a.get("name")]=a.get("content") or ""
        if tag=="link" and "alternate" in (a.get("rel") or "").split() and a.get("type") in (
                "application/rss+xml","application/atom+xml","application/feed+json") and a.get("href"):
            self.feeds.append(urllib.parse.urljoin(self.url,a["href"]))
        if tag=="a" and a.get("href"):
            self.anchor=urllib.parse.urljoin(self.url,a["href"]);self.links.setdefault(self.anchor,[])
            self.links[self.anchor].append(a.get("aria-label") or a.get("title") or "")
        if tag=="img" and self.anchor:self.links[self.anchor].append(a.get("alt") or "")
        if tag=="h1":self.heading=True
    def handle_endtag(self,tag):
        if tag=="a":self.anchor=None
        if tag=="h1":self.heading=False
    def handle_data(self,data):
        if self.heading:self.parts.append(data)
        if self.anchor:self.links[self.anchor].append(data)
    def listings(self):
        name=self.meta.get("og:title") or " ".join(self.parts).strip()
        desc=self.meta.get("og:description") or self.meta.get("description","")
        specific=r"\b(?:\d+\s*[- ]?(?:br\b|bedroom|bed |спальн)|villa\s+(?!rentals?\b|listings?\b|for\b|in\b)[A-Z][\w-]+)"
        links=[]
        for url,parts in self.links.items():
            t=" ".join(" ".join(parts).split())
            parsed=urllib.parse.urlsplit(url)
            if parsed.scheme!="https" or parsed.hostname!=urllib.parse.urlsplit(self.url).hostname or url.split("#")[0].rstrip("/")==self.url.rstrip("/"):continue
            if re.search(r"/(?:villas?|propert(?:y|ies)|listings?|accommodations?)/[^/]+",parsed.path,re.I) or re.search(specific,t,re.I):
                if t:links.append(dict(url=url,title=t[:180],note=t))
            if len(links)==20:break
        detail_path=re.search(r"/(?:villas?|propert(?:y|ies)|listings?|accommodations?)/[^/]+/?$",urllib.parse.urlsplit(self.url).path,re.I)
        if name and (detail_path or self.meta.get("og:type")=="product" or not links and re.search(specific,name+" "+desc,re.I)):
            return [dict(url=self.url,title=name,note=desc,photos=feed_photos(self.url,[self.meta.get("og:image")]))]
        return links

def read_feed(url,discover=True):
    req=urllib.request.Request(public_url(url),headers={"User-Agent":"VillaPanel/1.0"})
    with urllib.request.build_opener(SafeRedirect()).open(req,timeout=10) as response:
        raw=response.read(2_000_001);final=response.geturl()
        is_html=response.headers.get_content_type()=="text/html"
        charset=response.headers.get_content_charset() or "utf-8"
    if len(raw)>2_000_000: raise ValueError("Источник больше 2 МБ")
    if is_html or re.search(br"<(?:!doctype\s+html|html)\b",raw[:500],re.I):
        page=ListingsPage(final);page.feed(raw.decode(charset,errors="replace"))
        if discover and page.feeds:return read_feed(page.feeds[0],False)
        records=page.listings()
        if not records:raise ValueError("На странице не найдены ссылки на объявления. Возможно, требуется вход или страница загружает их через JavaScript.")
        return records
    if raw.lstrip().startswith((b"[",b"{")):
        doc=json.loads(raw); data=doc if isinstance(doc,list) else doc.get("items") if isinstance(doc,dict) else None
        if not isinstance(data,list):raise ValueError("В источнике не найден список объявлений")
        records=[]
        for x in data[:20]:
            if not isinstance(x,dict):continue
            url=x.get("url") or x.get("external_url","")
            photos=list(x["photos"]) if isinstance(x.get("photos"),list) else []
            photos.append(x.get("image"))
            photos.extend(a for a in x.get("attachments",[]) if isinstance(a,dict) and str(a.get("mime_type","")).startswith("image/"))
            records.append(dict(title=plain(x.get("title","")),url=url,note=plain(x.get("note") or x.get("content_text") or x.get("summary","")),area=x.get("area",""),beds=x.get("beds",""),price=x.get("price",""),phone=x.get("phone",""),photos=feed_photos(url,photos)))
        return records
    root=ET.fromstring(raw)
    if root.tag.split("}")[-1].lower() not in ("feed","rss","rdf"):raise ValueError("Формат источника пока не распознан")
    records=[]
    for item in (root.findall(".//item")+root.findall(".//{*}entry"))[:20]:
        title=item.find("{*}title");link=next((e for e in item.findall("{*}link") if e.get("rel","alternate")=="alternate"),None)
        if title is None or link is None:continue
        desc=next((x for x in item if x.tag.rsplit("}",1)[-1] in ("description","summary","content")),None)
        url=link.get("href") or link.text or ""
        images=[e.get("url") or e.get("href") for e in item.iter() if e.tag=="{http://search.yahoo.com/mrss/}thumbnail" or e.get("medium")=="image" or e.get("type","").startswith("image/")]
        records.append({"title":plain(title.text or ""),"url":url,"note":plain(desc.text or "") if desc is not None else "","photos":feed_photos(url,images)})
    return records

def facebook_source(url):
    return urllib.parse.urlsplit(url).hostname in ("facebook.com","www.facebook.com","m.facebook.com")

def save_source(db,data):
    url=str(data.get("url") or "").strip()
    if url.startswith("@"):url="https://t.me/"+url[1:]
    if not re.match(r"^https?://",url,re.I):url="https://"+url
    parts=urllib.parse.urlsplit(url)
    if not parts.hostname or "." not in parts.hostname or parts.scheme!="https" or parts.username or parts.password or parts.port not in (None,443) or re.search(r"\s",url):
        raise ValueError("Вставь ссылку на публичную страницу с объявлениями (https://…)")
    url=clean_url(url)
    if facebook_source(url):url=urllib.parse.urlunsplit(("https","www.facebook.com",urllib.parse.urlsplit(url).path,urllib.parse.urlsplit(url).query,""))
    handle=channel_handle(url)
    if parts.hostname.lower() in ("telegram.me","t.me","www.t.me"):
        if not handle:raise ValueError("Нужна публичная ссылка на канал Telegram, например t.me/имя_канала")
        canonical="https://t.me/"+handle
        existing=db.execute("SELECT url FROM sources WHERE url=? COLLATE NOCASE",(canonical,)).fetchone()
        url=existing[0] if existing else canonical
    description=str(data.get("description") or "").strip()
    if len(description)>4000:raise ValueError("Описание должно быть не длиннее 4000 знаков")
    db.execute("""INSERT INTO sources(url,title,mode,description,requested) VALUES(?,?,?,?,1)
        ON CONFLICT(url) DO UPDATE SET description=excluded.description,last='',error='',requested=1""",
        (url,data.get("title") or ("@"+handle if handle else parts.hostname),"draft" if data.get("mode")=="draft" else "review",description))
    return url

def matches_source(description,item):
    """Apply explicit room counts and monthly IDR ceilings when both sides give them."""
    rooms=r"(\d+)(?:\s*[-–—]\s*(\d+))?\s*(?:[- ]?bedrooms?|br\b|спальн\w*)"
    preference=re.search(r"(?:(от|до|минимум|максимум|at least|up to)\s+)?"+rooms,description,re.I)
    body=" ".join(str(item.get(k) or "") for k in ("title","note","price"))
    beds=str(item.get("beds") or "")
    found=re.search(rooms,beds+" "+body,re.I)
    if preference and (beds.isdigit() or found):
        n=int(beds) if beds.isdigit() else int(found[1])
        lo=int(preference[2]);hi=int(preference[3] or lo)
        modifier=(preference[1] or "").lower()
        if modifier in ("до","максимум","up to"):lo=0
        if modifier in ("от","минимум","at least"):hi=float("inf")
        if not lo<=n<=hi:return False
    millions=r"(\d+(?:[.,]\d+)?)\s*(?:млн|миллион\w*|millions?|jt|juta|m\b)"
    budget=re.search(r"(?:до|максимум|up to|max(?:imum)?)\s*(?:(?:idr|rp)\.?\s*)?"+millions,description,re.I)
    price=re.search(millions+r"\s*(?:(?:idr|rp|рупий)\s*)?(?:monthly\b|(?:/\s*|per\s+|в\s+|a\s+)(?:month\w*|bulan|месяц\w*))",body,re.I)
    if budget and price and not re.search(r"(?:USD|EUR|[$€])",price[0]+" "+description,re.I):
        return float(price[1].replace(",","."))<=float(budget[1].replace(",","."))
    return True

def store_results(db,src,items):
    for item in items[:15]:
        url=clean_url(item.get("original_url") or item.get("url"))
        if not item.get("title") or not url:continue
        if setting(db,"search_version")=="2" and not publication_allowed(item,datetime.now(BALI).date(),datetime.fromisoformat(criteria(db,for_run=True)["published_from"]).date()):continue
        if setting(db,"search_version")!="2" and not matches_source(src["description"],item):
            db.execute("DELETE FROM source_villas WHERE source_url=? AND villa=?",(src["url"],uid("villa",url)))
            continue
        vid=add_villa(db,dict(item,url=url,source_link=item.get("url"),source=src["title"],intake_source_url=src["url"],contact_mode=src["mode"],picked=url==src["url"]),True)
        db.execute("INSERT OR IGNORE INTO source_villas VALUES(?,?)",(src["url"],vid))

def due_sources(db):
    if setting(db,"paused")=="1":return []
    sources=[dict(r) for r in db.execute("""SELECT * FROM sources WHERE requested=1 OR
        (?=0 AND (last='' OR julianday(last)<=julianday('now','-15 minutes'))) ORDER BY requested DESC,last,url""",
        (int(setting(db,"paused")=="1"),))]
    if setting(db,"search_version")=="2":
        finished=json.loads(setting(db,"progress_sources","{}"))
        return [s for s in sources if (ordinary_channel(s["url"]) and s["url"] not in finished and s["error"]!=WEB_PENDING)
                or (facebook_source(s["url"]) and urllib.parse.urlsplit(s["url"]).path.startswith("/marketplace"))]
    return sources

def scan_channel(app,src,run_id,*,numbers=None,reason="",recheck=False):
    import search_progress
    def current(db):
        return setting(db,"run_id")==run_id and setting(db,"paused")!="1" and not search_progress.terminal(db)
    def active():
        with app.db("work") as db:return current(db)
    with app.db("work") as db:
        if not current(db):return
        profile=criteria(db,for_run=True)
    title,scanned,items,error=src.get("title") or "@"+channel_handle(src["url"]),0,[],""
    def fetch(url):return telegram_read(app,url)
    try:
        today=datetime.now(BALI).date()
        if reason:error=reason[:250]
        elif numbers is not None:scanned,items=read_group_posts(src["url"],numbers,profile,today,active,fetch=fetch)
        else:title,scanned,items=read_channel(src["url"],profile,today,active=active,fetch=fetch)
    except GroupPreviewRequired as exc:
        with app.db("work") as db:
            db.execute("BEGIN IMMEDIATE")
            if not current(db) or src["url"] in json.loads(setting(db,"progress_sources","{}")):return
            if setting(db,"search_chat"):
                db.execute("UPDATE sources SET title=?,error=?,requested=0 WHERE url=?",(str(exc),WEB_PENDING,src["url"]))
                return
        error="История группы доступна в Telegram Web. Для чтения подключи браузер панели."
    except (ValueError,OSError,LookupError) as exc:
        error=str(exc)[:250]
    with app.db("work") as db:
        known={item["url"] for item in items if db.execute("SELECT 1 FROM villas WHERE id=?",(uid("villa",item["url"]),)).fetchone()}
    for item in items:
        if item["url"] in known:continue
        if not active():return
        if error:break
        for photo in item["photos"]:
            try:telegram_read(app,photo["url"],photo=photo)
            except ValueError as exc:
                error=str(exc)[:250]
                break
    with app.db("work") as db:
        db.execute("BEGIN IMMEDIATE")
        if not current(db):return
        finished=json.loads(setting(db,"progress_sources","{}"))
        if src["url"] in finished and not (recheck and finished[src["url"]]):return
        if not db.execute("SELECT 1 FROM sources WHERE url=?",(src["url"],)).fetchone():return
        added=0
        for item in items:
            vid=uid("villa",item["url"])
            if db.execute("SELECT 1 FROM villas WHERE id=?",(vid,)).fetchone():
                db.execute("INSERT OR IGNORE INTO source_villas VALUES(?,?)",(src["url"],vid))
                continue
            store_results(db,dict(src,title=title),[item])
            added+=int(bool(db.execute("SELECT 1 FROM source_villas WHERE source_url=? AND villa=?",(src["url"],vid)).fetchone()))
        if not error:db.execute("INSERT OR REPLACE INTO channel_checks VALUES(?,?,?,?)",(src["url"],run_id,scanned,added))
        db.execute("UPDATE sources SET last=CASE WHEN ?='' THEN ? ELSE last END,error=?,requested=0,title=CASE WHEN ?='' THEN ? ELSE title END WHERE url=?",
                   (error,now(),error,error,title,src["url"]))
        search_progress.finish_source(db,src,error)
        return dict(scanned=scanned,added=added,error=error)


def scan_sources(app):
    with app.db("work") as db:
        run_id=setting(db,"run_id")
        sources=[r for r in due_sources(db) if not facebook_source(r["url"])]
    for src in sources:
        if ordinary_channel(src["url"]):
            scan_channel(app,src,run_id)
            continue
        with app.db("work") as db:
            if setting(db,"paused")=="1" or setting(db,"run_id")!=run_id:return
        try:
            items=read_feed(src["url"]);error=""
        except (ValueError,OSError,LookupError,ET.ParseError) as exc:
            items=[];error=str(exc)[:250]
        with app.db("work") as db:
            current=db.execute("SELECT * FROM sources WHERE url=?",(src["url"],)).fetchone()
            if not current or current["description"]!=src["description"]:continue
            if setting(db,"paused")=="1" or setting(db,"run_id")!=run_id:return
            store_results(db,current,items)
            db.execute("UPDATE sources SET last=?,error=?,requested=0 WHERE url=?",(now(),error,src["url"]))

def whatsapp_export(db,text,thread,owner,day_first=True,offset="+08:00"):
    if not owner.strip():raise ValueError("Укажите своё имя в экспорте WhatsApp")
    tz=re.fullmatch(r"([+-])(\d{2}):(\d{2})",offset)
    if not tz or int(tz[2])>14 or int(tz[3])>59:raise ValueError("Некорректный часовой пояс экспорта")
    zone=timezone((1 if tz[1]=="+" else -1)*timedelta(hours=int(tz[2]),minutes=int(tz[3])))
    pattern=re.compile(r"^\[?(\d{1,4}[./-]\d{1,2}[./-]\d{2,4}),?\s+(\d{1,2}:\d{2}(?::\d{2})?(?:\s*[AP]M)?)\]?\s*(?:-\s*)?([^:]+):\s?(.*)$",re.I)
    rows=[];current=None
    for line in text.replace("\u200e","").replace("\u202f"," ").replace("\ufeff","").splitlines():
        m=pattern.match(line)
        if m:
            daynums=re.split(r"[./-]",m[1])
            if len(daynums[0])==4:y,mo,d=map(int,daynums)
            else:
                d,mo,y=map(int,daynums)
                if not day_first:d,mo=mo,d
                if y<100:y+=2000
            clock=m[2].upper().replace(" ","")
            fmt=("%I:%M:%S%p" if clock.count(":")==2 else "%I:%M%p") if clock.endswith(("AM","PM")) else ("%H:%M:%S" if clock.count(":")==2 else "%H:%M")
            t=datetime.strptime(clock,fmt).time()
            stamp=datetime(y,mo,d,t.hour,t.minute,t.second,tzinfo=zone).isoformat()
            current=dict(channel="whatsapp",thread=thread,direction="out" if m[3].strip()==owner.strip() else "in",stamp=stamp,body=m[4])
            rows.append(current)
        elif current:
            if re.match(r"^\[?\d{1,4}[./-]\d{1,2}[./-]\d{2,4},?\s",line):current=None
            else:current["body"]+="\n"+line
    if not rows:raise ValueError("Реплики в экспорте не распознаны")
    for m in sorted(rows,key=lambda m:m["stamp"]):ingest(db,m)
    return len(rows)

class SheetSync:
    def __init__(self,google,sheet_id):
        self.g=google;self.base="https://sheets.googleapis.com/v4/spreadsheets/"+urllib.parse.quote(sheet_id,safe="")
    def values(self,rng):
        return self.g.api(self.base+"/values/"+urllib.parse.quote(rng,safe="")).get("values",[])
    def meta(self):
        return {x["properties"]["title"]:x["properties"]["sheetId"] for x in self.g.api(self.base+"?fields=sheets(properties(sheetId,title))").get("sheets",[])}
    def ensure(self,titles):
        meta=self.meta()
        req=[{"addSheet":{"properties":{"title":t}}} for t in titles if t not in meta]
        if req:self.g.api(self.base+":batchUpdate","POST",{"requests":req})
    def mirror(self,title,headers,rows):
        self.ensure([title])
        old=self.values("'"+title+"'!A:Z")
        if old and old[0]!=headers:raise ValueError("Чужая структура вкладки "+title)
        positions={r[0]:i for i,r in enumerate(old[1:],2) if r}
        if len(positions)!=len([r for r in old[1:] if r]):raise ValueError("Повторяющиеся ID в "+title)
        data=[];n=max(1,len(old))
        if not old:data.append({"range":"'"+title+"'!A1","values":[headers]})
        for row in rows:
            pos=positions.get(row[0])
            if pos and (old[pos-1]+[""]*len(headers))[:len(headers)]==row:continue
            if not pos:n+=1;pos=n
            data.append({"range":"'"+title+"'!A"+str(pos),"values":[row]})
        if data:self.g.api(self.base+"/values:batchUpdate","POST",{"valueInputOption":"RAW","data":data})

    def sync(self,db,sheetname):
        tab="'"+sheetname.replace("'","''")+"'"
        rows=self.values(tab+"!A:H")
        if not rows or rows[0][0].strip()!="Ссылка":raise ValueError("Не узнаю заголовки исходной таблицы")
        meta=self.meta(); gid=meta[sheetname]
        def key(r):
            r=(r+[""]*8)[:8]
            return clean_url(r[0]) or uid("sheet",r[3],r[6],r[2])
        pos={}
        for i,r in enumerate(rows[1:],2):
            if r:pos.setdefault(uid("villa",key(r)),[]).append(i)
        updates=[];synced=[];conflicts=[]
        for v in db.execute("SELECT * FROM villas WHERE dirty=1 AND sheetrow IS NOT NULL"):
            indexes=pos.get(v["id"],[])
            if len(indexes)!=1:conflicts.append(v["id"]);continue
            i=indexes[0];r=(rows[i-1]+[""]*8)[:8]
            if r[5] not in (v["sheet_status"],v["next_step"]):
                conflicts.append(v["id"]);continue
            def cell(col,value):
                return {"updateCells":{"start":{"sheetId":gid,"rowIndex":i-1,"columnIndex":col},"rows":[{"values":[{"userEnteredValue":{"stringValue":value}}]}],"fields":"userEnteredValue"}}
            updates.append(cell(5,v["next_step"]))
            if v["phone"] and not r[7]:updates.append(cell(7,v["phone"]))
            color={"available":{"red":.824,"green":.91,"blue":.8},"unavailable":{"red":.957,"green":.8,"blue":.8}}.get(v["available"])
            if v["available"]=="unsuitable":color={"red":.87,"green":.85,"blue":.9}
            if v["available"]=="unknown" and v["manual_at"]:color={"red":1,"green":1,"blue":1}
            if color:
                updates.append({"repeatCell":{"range":{"sheetId":gid,"startRowIndex":i-1,"endRowIndex":i,"startColumnIndex":0,"endColumnIndex":26},"cell":{"userEnteredFormat":{"backgroundColorStyle":{"rgbColor":color}}},"fields":"userEnteredFormat.backgroundColorStyle"}})
            synced.append((v["next_step"],v["id"]))
            rows[i-1]=list(r);rows[i-1][5]=v["next_step"]
        if updates:self.g.api(self.base+":batchUpdate","POST",{"requests":updates})
        db.executemany("UPDATE villas SET dirty=0,sheet_status=? WHERE id=?",synced)
        # Preserve the last-known user text for unresolved write conflicts.
        old={v["id"]:v["sheet_status"] for v in db.execute("SELECT id,sheet_status FROM villas WHERE dirty=1")}
        known={r[0] for r in db.execute("SELECT id FROM villas")}
        import_sheet(db,rows)
        for i,row in enumerate(rows[1:],2):
            r=(row+[""]*8)[:8]
            vid=uid("villa",key(row))
            if vid not in pos or not r[0]:continue
            if r[7]:
                db.execute("UPDATE villas SET phone=? WHERE id=?",(r[7],vid))
                if phone_key(r[7]):bind(db,"whatsapp",phone_key(r[7]),vid)
            if vid not in known and not r[4] and not r[5]:
                decide_listing(db,vid,{"title":r[3] or r[0],"beds":r[1],"picked":True,"note":r[3]})
            elif vid in known and vid not in old and r[5]:
                db.execute("UPDATE villas SET next_step=? WHERE id=? AND dirty=0",(r[5],vid))
        db.executemany("UPDATE villas SET sheet_status=? WHERE id=?",[(old[x],x) for x in conflicts if x in old])
        if conflicts:log(db,"Таблица",str(len(conflicts))+" строк изменены вручную или перестали однозначно определяться")
        views=[("Новые от агентов","alternative=1 OR source LIKE 'Предложение агента%'"),("Подбор пайплайна","sheetrow IS NULL AND alternative=0")]
        for title,where in views:
            self.mirror(title,["ID","Вилла","Ссылка","Цена","Телефон","Статус","Источник"],[[v[k] or "" for k in ("id","title","url","price","phone","next_step","source")] for v in db.execute("SELECT * FROM villas WHERE "+where)])
        labels={"reserved":"Личный резерв","offered":"На согласовании","calendar_pending":"Запись в календарь","recorded":"В календаре","confirmed":"Подтверждено","conflict":"Нужно другое время","revoked":"Отменено","declined":"Просмотр отклонён","reschedule":"Подбираем время"}
        visits=[]
        for row in db.execute("""SELECT p.id,v.title,p.start,p.pin,p.state,p.detail,c.channel,c.name,c.phone,c.thread
                                FROM proposals p JOIN villas v ON v.id=p.villa
                                LEFT JOIN visit_contacts c ON c.proposal=p.id ORDER BY p.start"""):
            r=list(row[:6]);earlier=r[5]=="Ранее согласовано в переписке" and r[4]=="reserved"
            r[4]="Просмотр согласован" if earlier else labels.get(r[4],r[4])
            channel={"whatsapp":"WhatsApp","messenger":"Facebook Messenger"}.get(row["channel"])
            if channel:
                contact=" · ".join(filter(None,(channel,row["name"],row["phone"] or row["thread"])))
                r[5]=contact if earlier or not r[5] else r[5]+" · "+contact
            visits.append(r)
        self.mirror("Просмотры пайплайна",["ID","Вилла","Начало по Бали","Точка","Состояние","Примечание"],visits)
    def journal(self,db):
        self.mirror("Переписка",["ID","Время","Канал","Чат","ID виллы","Направление","Текст"],[[x or "" for x in row] for row in db.execute("SELECT id,stamp,channel,thread,villa,direction,body FROM messages ORDER BY stamp")])

