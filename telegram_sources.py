"""Read public Telegram channel previews and their original, dated posts."""
import base64
import io
import re
from datetime import date, datetime
from html.parser import HTMLParser
from urllib.parse import urlsplit
from urllib.request import Request, build_opener

from core import BALI, availability_date
from gallery import PHOTO_LIMIT, image_url, image_type
import search_profile as profile

HANDLE = re.compile(r"(?:s/)?([A-Za-z][A-Za-z0-9_]{3,31})(?:/\d+)?/?$")
RESERVED = {"share","joinchat","login","proxy","socks","addstickers","addemoji","contact","invoice","confirmphone","boost","giftcode","premium","addlist","resolve"}
AREAS_RU = dict(Seseh="сесех|сесехе|сесеха", Pererenan="переренан[ае]?|переренане", Munggu="мунггу", Cemagi="чемаги|цемаги", Canggu="чангу", Berawa="берава|берава́|бераве", Tibubeneng="тибубененг", **{"Tumbak Bayuh":"тумбак баюх"})
TYPES = {"room":r"private room|room in (?:a |the )?(?:shared )?villa|комнат[ауы] (?:в|на) .*вилл", "apartment":r"apart(?:ment|emen)|studio apartment|квартир[ауы]|апартамент", "house":r"townhouse|private house|\bhouse\b|таунхаус|\bдом\b", "villa":r"villa|вилл[аыеу]"}
VOID = {"area","base","br","col","embed","hr","img","input","link","meta","param","source","track","wbr"}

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

    def handle_starttag(self,tag,attrs):
        attrs=dict(attrs)
        classes=(attrs.get("class") or "").split()
        parent=self.stack[-1] if self.stack else (None,None,False)
        post,body=parent[1:]
        link=attrs.get("href") or ""
        if tag=="meta" and attrs.get("property")=="og:title":self.title=attrs.get("content") or ""
        if "tgme_channel_info" in classes:self.recognized=True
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
        if tag not in VOID:self.stack.append((tag,post,body))

    def handle_endtag(self,tag):
        for i in range(len(self.stack)-1,-1,-1):
            if self.stack[i][0]==tag:
                del self.stack[i:]
                break

    def handle_data(self,data):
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
    except (OSError,ValueError,Image.DecompressionBombError):return


def public_page(url):
    from inputs import SafeRedirect,public_url
    with build_opener(SafeRedirect()).open(Request(public_url(url),headers={"User-Agent":"Mozilla/5.0 (compatible; BaliVillaScout/1.0)"}),timeout=12) as response:
        data=response.read(3_000_001)
    if len(data)>3_000_000:raise ValueError("Страница Telegram слишком большая")
    return data.decode("utf-8")

def candidate(handle,post,criteria,today):
    text="".join(post["parts"]).strip()
    if not text:return None
    title=text.splitlines()[0].strip()[:180]
    if re.search(r"\b(?:ищу|ищем|сниму|looking for|want to rent)\b",title,re.I):return None
    location=next((line for line in text.splitlines() if re.match(r"^(?:📍|location\s*[:·]|район\s*[:·])",line,re.I)),title)
    def areas_in(part):
        return [a for a in profile.AREAS if re.search(r"\b(?:"+re.escape(a)+"|"+AREAS_RU[a]+r")\b",part,re.I)]
    areas=areas_in(location) or areas_in(title) or areas_in(text)
    area=next((a for a in areas if a in criteria["areas"]),None)
    kind=next((k for block in (title,text) for k,pattern in TYPES.items() if re.search(pattern,block,re.I)),None)
    if not area or kind not in criteria["housing"]:return None
    if re.search(r"(?:только посуточно|daily only|daily rental only)",text,re.I):return None
    url=f"https://t.me/{handle}/{post['number']}"
    item=dict(url=url,title=title,area=area,housing_type=kind,published_on=post["date"].isoformat(),
              note=text,author_description=text,photos=[dict(url=u,source=url) for u in post["photos"]])
    # Russian channels often put the currency after a period label, e.g. "Месяц: 28 млн IDR".
    rate=re.search(r"(?:месяц|помесячно)\s*[:–-]\s*"+profile.AMOUNT+r"(?![\d.,])",text,re.I)
    if rate and not re.match(r"\s*(?:USD|EUR|[$€])",text[rate.end():],re.I):
        item["monthly_idr"]=profile.idr_amount(rate["number"])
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
    floor=date.fromisoformat(criteria["published_from"])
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
