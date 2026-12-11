"""Read public Telegram channel previews and their original, dated posts."""
import base64
import fcntl
import gzip
import io
import re
import time
from datetime import date, datetime, timedelta
from email.utils import parsedate_to_datetime
from html.parser import HTMLParser
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import Request, build_opener

from core import BALI, availability_date, put, setting
from gallery import PHOTO_LIMIT, image_url, image_type
from service_limits import restriction
import search_profile as profile

HANDLE = re.compile(r"(?:s/)?([A-Za-z][A-Za-z0-9_]{3,31})(?:/\d+)?/?$")
RESERVED = {"share","joinchat","login","proxy","socks","addstickers","addemoji","contact","invoice","confirmphone","boost","giftcode","premium","addlist","resolve"}
AREAS_RU = dict(Seseh="сесех|сесехе|сесеха", Pererenan="переренан[ае]?|переренане", Munggu="мунггу", Cemagi="чемаги|цемаги", Canggu="чангу", Berawa="берава|берава́|бераве", Tibubeneng="тибубененг", **{"Tumbak Bayuh":"тумбак баюх?|tumbakbayuh"})
TYPES = {"room":r"private room|room in (?:a |the )?(?:shared )?villa|комнат[ауы] (?:в|на) .*вилл", "apartment":r"apart(?:ment|emen)|studio apartment|квартир[ауы]|апартамент", "house":r"townhouse|private house|\bhouse\b|таунхаус|\bдом\b", "villa":r"villa|вилл[аыеу]"}
VOID = {"area","base","br","col","embed","hr","img","input","link","meta","param","source","track","wbr"}
WEB_PENDING = "Ожидает проверки в Telegram Web"

class GroupPreviewRequired(ValueError):
    pass

def publication_floor(criteria,today):
    return max(date.fromisoformat(criteria["published_from"]),today-timedelta(days=4))

def channel_handle(url):
    parts=urlsplit(url)
    if parts.scheme!="https" or parts.netloc.lower() not in ("t.me","telegram.me","www.t.me"):return ""
    match=HANDLE.fullmatch(parts.path.lstrip("/"))
    if not match or match[1].lower() in RESERVED:return ""
    return match[1]

def ordinary_channel(url):
    handle=channel_handle(url)
    return bool(handle and handle.lower()!="hithouseapp")

class Preview(HTMLParser):
    def __init__(self,handle):
        super().__init__()
        self.handle=handle
        self.stack=[]
        self.posts=[]
        self.title=""
        self.before=None
        self.recognized=False
        self.group_landing=False
        self.extra_depth=None

    def handle_starttag(self,tag,attrs):
        attrs=dict(attrs)
        classes=(attrs.get("class") or "").split()
        parent=self.stack[-1] if self.stack else (None,None,False)
        post,body=parent[1:]
        link=attrs.get("href") or ""
        if tag=="meta" and attrs.get("property")=="og:title":self.title=attrs.get("content") or ""
        if "tgme_channel_info" in classes:self.recognized=True
        if "tgme_page_extra" in classes:self.extra_depth=len(self.stack)+1
        if "tme_messages_more" in classes:
            match=re.search(r"[?&]before=(\d+)",link)
            if match:self.before=int(match[1])
        key=attrs.get("data-post","").split("/")
        if len(key)==2 and key[0].lower()==self.handle.lower() and key[1].isdigit():
            post={"number":int(key[1]),"parts":[],"photos":[],"date":None}
            self.posts.append(post)
        if post is not None:
            if "tgme_widget_message_text" in classes:body=True
            if body and tag=="br":post["parts"].append("\n")
            if tag=="time" and attrs.get("datetime"):
                try:
                    stamp=datetime.fromisoformat(attrs["datetime"].replace("Z","+00:00"))
                    if stamp.tzinfo:post["date"]=stamp.astimezone(BALI).date()
                except ValueError:pass
            if "tgme_widget_message_photo_wrap" in classes:
                match=re.search(r"""background-image:\s*url\(['"]?([^)'"]+)""",attrs.get("style",""))
                if match and image_url(match[1]) and match[1] not in post["photos"] and len(post["photos"])<PHOTO_LIMIT:
                    post["photos"].append(match[1])
            if tag=="video" or "tgme_widget_message_video_thumb" in classes:
                thumb=re.search(r"""background-image:\s*url\(['"]?([^)'"]+)""",attrs.get("style",""))
                poster=image_url(attrs.get("poster") or (thumb[1] if thumb else ""))
                if poster and not post.get("video_poster"):post["video_poster"]=poster
        if tag not in VOID:self.stack.append((tag,post,body))

    def handle_endtag(self,tag):
        for i in range(len(self.stack)-1,-1,-1):
            if self.stack[i][0]==tag:
                del self.stack[i:]
                if self.extra_depth and len(self.stack)<self.extra_depth:self.extra_depth=None
                break

    def handle_data(self,data):
        if self.extra_depth and re.search(r"\bmembers?\b",data,re.I):self.group_landing=True
        if self.stack:
            _,post,body=self.stack[-1]
            if post is not None and body:post["parts"].append(data)

def cache_image(photo):
    from inputs import SafeRedirect, public_url
    from PIL import Image, ImageOps
    address=photo["url"]
    if not re.fullmatch(r"(?:cdn\d*\.)?(?:telesco\.pe|telegram-cdn\.org)",urlsplit(address).hostname or ""):return
    try:
        with build_opener(SafeRedirect()).open(Request(public_url(address),headers={"Accept":"image/*"}),timeout=8) as response:
            raw=response.read(8_000_001)
        if len(raw)>8_000_000 or not image_type(raw):return
        if len(raw)>400_000:
            with Image.open(io.BytesIO(raw)) as image:
                preview=ImageOps.exif_transpose(image).convert("RGB")
                preview.thumbnail((960,960))
                output=io.BytesIO()
                preview.save(output,"JPEG",quality=78)
                raw=output.getvalue()
        if len(raw)<=400_000:photo["data"]=base64.b64encode(raw).decode()
    except HTTPError as exc:
        if exc.code in (429,503) or exc.headers.get("Retry-After"):raise
    except (OSError,ValueError,Image.DecompressionBombError):return


def public_page(url):
    from inputs import SafeRedirect,public_url
    with build_opener(SafeRedirect()).open(Request(public_url(url),headers={"User-Agent":"Mozilla/5.0 (compatible; BaliVillaScout/1.0)"}),timeout=12) as response:
        data=response.read(3_000_001)
    if len(data)>3_000_000:raise ValueError("Страница Telegram слишком большая")
    return data.decode("utf-8")

def retry_time(header, clock):
    value=(header or "").strip()
    if value.isdecimal():
        return clock+max(1,int(value))
    try:
        return max(clock+1,parsedate_to_datetime(value).timestamp())
    except (TypeError,ValueError,OverflowError):
        return clock+3600

def wait_message(until):
    return "Telegram попросил подождать до "+datetime.fromtimestamp(until,BALI).strftime("%d.%m %H:%M")+" по Бали"

def telegram_read(app,url,fetch=public_page,*,photo=None):
    # The panel worker and the group import CLI share the same public source.
    # Serialize external reads without holding the main application database lock.
    with (app.root/"telegram-read.lock").open("a") as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        clock=time.time()
        with app.db("work") as db:
            if photo is None:
                cached=db.execute("SELECT html FROM telegram_page_cache WHERE url=? AND expires>?",(url,clock)).fetchone()
                if cached:return gzip.decompress(cached[0]).decode()
            until=float(setting(db,"telegram_retry_after","0"))
            held=restriction(db,"telegram")
            if held:raise ValueError(held)
            if until>clock:raise ValueError(wait_message(until))
        try:
            if photo is not None:return cache_image(photo)
            html=fetch(url)
        except HTTPError as exc:
            if exc.code not in (429,503) and not exc.headers.get("Retry-After"):raise
            until=retry_time(exc.headers.get("Retry-After"),time.time())
            with app.db("work") as db:put(db,"telegram_retry_after",until)
            raise ValueError(wait_message(until)) from exc
        # Refresh the head of a channel quickly. Published originals and older pages
        # can serve several searches, including ones with different housing filters.
        ttl=6*3600 if "?" in url else 120
        with app.db("work") as db:
            db.execute("DELETE FROM telegram_page_cache WHERE expires<=?",(clock,))
            db.execute("INSERT OR REPLACE INTO telegram_page_cache VALUES(?,?,?)",
                       (url,clock+ttl,gzip.compress(html.encode(),compresslevel=1)))
        return html

def candidate(handle,post,criteria,today):
    text="".join(post["parts"]).strip()
    if not text:return None
    title=text.splitlines()[0].strip()[:180]
    seekers=re.search(r"\b(?:ищу|ищем|сниму|снимем|looking for|want to rent)\b",text[:250],re.I)
    roommate_offer=bool(re.search(r"(?:ищу|ищем)\s+(?:хороших\s+)?сосед",text[:250],re.I)
                        and re.search(r"готов[ао] к заселению|комнат[ауы].{1,45}(?:вилл|свободн)|свободн.{0,30}комнат",text,re.I))
    if seekers and not roommate_offer and not re.search(r"\b(?:сдаю|сдам|сдаётся|сдается|for rent)\b",text[:250],re.I):return None
    location=next((line for line in text.splitlines() if re.match(r"^(?:📍|location\s*[:·]|район\s*[:·])",line,re.I)),title)
    def areas_in(part):
        return [a for a in profile.AREAS if re.search(r"\b(?:"+re.escape(a)+"|"+AREAS_RU[a]+r")\b",part,re.I)]
    areas=areas_in(location) or areas_in(title) or areas_in(text)
    area=next((a for a in areas if a in criteria["areas"]),None)
    kind=next((k for block in (title,text) for k,pattern in TYPES.items() if re.search(pattern,block,re.I)),None)
    if roommate_offer:kind="room"
    if not area or kind not in criteria["housing"]:return None
    if re.search(r"(?:только посуточно|daily only|daily rental only)",text,re.I):return None
    url=f"https://t.me/{handle}/{post['number']}"
    item=dict(url=url,title=title,area=area,housing_type=kind,published_on=post["date"].isoformat(),
              note=text,author_description=text,photos=[dict(url=u,source=url) for u in post["photos"]])
    if not item["photos"] and post.get("video_poster"):
        item["photos"]=[dict(url=post["video_poster"],source=url,kind="video_frame")]
    # Russian channels often put the currency after a period label, e.g. "Месяц: 28 млн IDR".
    rate=re.search(r"(?:месяц|помесячно)\s*[:–-]\s*"+profile.AMOUNT+r"(?![\d.,])",text,re.I)
    if rate and not re.match(r"\s*(?:USD|EUR|[$€])",text[rate.end():],re.I):
        item["monthly_idr"]=profile.idr_amount(rate["number"])
    rate_after=re.search(r"(?<![\d.,])(?:(?:IDR|Rp\.?)\s*)?(?P<number>\d{1,3}(?:[ .,]\d{3}){2,}|\d+(?:[.,]\d+)?\s*(?:млн|мл))\s*(?:IDR|рупий)?\s*(?:/\s*|в\s+|за\s+)?мес(?:яц)?\b",text,re.I)
    if rate_after:
        item["monthly_idr"]=profile.idr_amount(rate_after["number"])
    shared,beds,monthly,_=profile.classify(item,post["date"])
    term,annual=profile.rental_terms(item)
    available=availability_date(text,today)
    if available and available>date.fromisoformat(criteria["move_in_by"]):return None
    if beds.isdigit() and profile.bedroom_group(beds) not in criteria["bedrooms"]:return None
    if not term and monthly and monthly>criteria["monthly_idr"]:return None
    if re.search(r"(?:сутки|посуточн|per night|nightly|daily rate)",text,re.I) and not (term or monthly or re.search(r"месяц|monthly|per month|/month",text,re.I)):return None
    if monthly is None and not item["photos"] and not annual:return None
    item.update(beds=beds,monthly_idr=None if term else monthly,lease_term=term,annual_idr=annual)
    return item

def read_channel(url,criteria,today,fetch=public_page,active=lambda:True):
    handle=channel_handle(url)
    floor=publication_floor(criteria,today)
    address="https://t.me/s/"+handle
    before=None
    seen=set()
    items=[]
    title="@"+handle
    scanned=0
    while active():
        page=Preview(handle)
        page.feed(fetch(address+(f"?before={before}" if before else "")))
        page.close()
        if not page.posts and not page.recognized:
            if page.group_landing and page.title:raise GroupPreviewRequired(page.title)
            raise ValueError("Telegram не открыл публичную ленту. Проверьте ссылку и публичный доступ к публикациям.")
        if page.title:title=page.title
        for post in page.posts:
            day=post["date"]
            if post["number"] in seen or not day or not floor<=day<=today:continue
            seen.add(post["number"])
            scanned+=1
            row=candidate(handle,post,criteria,today)
            if row:items.append(row)
        # The preview is paginated by message ID. A pinned post with an older date can appear alongside recent posts.
        dated=[p for p in page.posts if p["date"]]
        oldest=min(dated,key=lambda p:p["number"]) if dated else None
        if not page.before or (oldest and oldest["date"]<floor and oldest["number"]>=page.before):break
        if before and page.before>=before:raise ValueError("Telegram повторил страницу истории, проверка неполная")
        before=page.before
    return title,scanned,items

def read_group_posts(url,numbers,criteria,today,active,fetch=public_page):
    handle=channel_handle(url)
    if not isinstance(numbers,list) or any(type(n) is not int or n<=0 for n in numbers):
        raise ValueError("Нужен список номеров видимых публичных сообщений")
    numbers=list(dict.fromkeys(numbers))
    floor=publication_floor(criteria,today)
    def read(number):
        page=Preview(handle)
        page.feed(fetch(f"https://t.me/{handle}/{number}?embed=1&mode=tme"))
        page.close()
        post=next((p for p in page.posts if p["number"]==number),None)
        if not post:raise ValueError(f"Telegram не отдал оригинал сообщения {number}")
        return post
    scanned=0
    items=[]
    for number in numbers:
        if not active():raise ValueError("Проверка остановлена")
        post=read(number)
        if not post["date"] or not floor<=post["date"]<=today:continue
        scanned+=1
        item=candidate(handle,post,criteria,today)
        if item:items.append(item)
    return scanned,items
