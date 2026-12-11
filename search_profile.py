"""Conditions for the December 2026 coastal search. Input dates refer to the original post."""
import json
import re
from datetime import date, timedelta

LAST_DAY = date(2026,12,17)
FIRST_POST = date(2026,12,2)
BUDGET = 40_000_000
AREAS = ("Seseh", "Pererenan", "Munggu", "Cemagi", "Tumbak Bayuh", "Canggu", "Berawa", "Tibubeneng")
HOUSING = ("villa", "house", "room", "apartment")
BEDROOMS = ("1", "2", "3", "4+")
DEFAULT_CRITERIA = dict(areas=list(AREAS[:2]), housing=list(HOUSING[:3]), bedrooms=list(BEDROOMS[:2]),
                        published_from=FIRST_POST.isoformat(), move_in_by=LAST_DAY.isoformat(), monthly_idr=BUDGET)


def criteria(db, for_run=False):
    from core import setting
    saved = setting(db, "run_search_criteria") if for_run and setting(db, "run_id") else ""
    return {**DEFAULT_CRITERIA, **json.loads(saved or setting(db, "search_criteria", "{}"))}


def save_criteria(db, data, today):
    from core import put, setting
    selected = {}
    for key, options in (("areas", AREAS), ("housing", HOUSING), ("bedrooms", BEDROOMS)):
        values = data.get(key)
        if not isinstance(values, list) or not values or any(value not in options for value in values):
            raise ValueError("Выбери хотя бы один район, тип жилья и число спален")
        selected[key] = [option for option in options if option in values]
    try:
        cutoff = date.fromisoformat(data["published_from"])
        deadline = date.fromisoformat(data["move_in_by"])
    except (KeyError, TypeError, ValueError):
        raise ValueError("Укажи даты начала публикаций и заезда") from None
    if cutoff > today:
        raise ValueError("Дата начала публикаций не может быть позже сегодняшнего дня")
    if deadline < today:
        raise ValueError("Крайняя дата заезда не может быть в прошлом")
    budget = data.get("monthly_idr")
    if type(budget) is not int or not 1_000_000 <= budget <= 500_000_000:
        raise ValueError("Укажи бюджет от 1 до 500 млн IDR")
    selected.update(published_from=cutoff.isoformat(),move_in_by=deadline.isoformat(),monthly_idr=budget)
    if setting(db,"run_id") and not setting(db,"run_search_criteria"):
        put(db,"run_search_criteria",json.dumps(criteria(db)))
    put(db,"search_criteria",json.dumps(selected))
    put(db,"deadline",selected["move_in_by"])
    return selected


def type_of(item, shared):
    stated = item.get("housing_type")
    if shared:return "room"
    if stated in ("flat", "condo", "apartment"):return "apartment"
    if stated in HOUSING:return stated
    title = str(item.get("title") or "")
    if re.search(r"^(?:\d[- ]?(?:br|bedroom)s?\s+)?(?:apartment|condo|квартира)\b",title,re.I):return "apartment"
    if re.search(r"\b(?:townhouse|separate house|private house|отдельный дом|дом в комплексе)\b",title,re.I):return "house"
    return "villa"


def matches_area(text, areas):
    return any(re.search(r"\b"+re.escape(name)+r"\b",text,re.I) for name in areas)


def bedroom_group(beds):
    return "4+" if beds.isdigit() and int(beds)>=4 else beds

SHARED = re.compile(r"\b(?:private|single|spacious|double|one|1) (?:bed)?room (?:for rent )?in (?:a |our |the )?(?:shared |[\w-]+ )?(?:villa|house)|\bshared villa\b|\broom for rent\b|комнат[ауые] (?:в|на) (?:общей |)вилле",re.I)

# Rental periods refer to the contract. Monthly instalments can still require a year.
YEAR = r"(?:\byearly\b|\bannual(?:ly)?\b|\bper year\b|/\s*(?:years?|yr)\b|\btahunan\b|(?:per|/)\s*tahun\b|(?:на|за|в)\s+(?:один\s+)?год\b|годов(?:ая|ой|ую|ые|ым|ом)|\bper annum\b|\b(?:one|1)[ -]year\s+(?:rent(?:al)?|lease|contract)\b)"
ANNUAL_ONLY = re.compile(r"(?:yearly|annual(?:ly)?|tahunan)\s+only|only\s+(?:yearly|annual(?:ly)?|tahunan)|только\s+(?:годов|(?:(?:за|на)\s+)?(?:один\s+)?год)|(?:min(?:imum)?\.?\s*(?:stay|rent(?:al)?|lease|term)?\s*[:=-]?\s*(?:(?:12|twelve)[ -]*months?|(?:one|1|a)[ -]+year)|at least\s+(?:one|1|a)\s+year)|(?:12[ -]month|(?:one|1)[ -]year|annual)\s+(?:contract|commitment|lease)\s+(?:required|only)",re.I)
LONG_ONLY = re.compile(r"\b(?:min(?:imum)?\.?\s*(?:stay|rent(?:al)?|lease|term)?\s*[:=-]?\s*(?:[3-9]|1[01]|three|four|five|six|nine)[ -]*months?|(?:long[ -]term|quarterly) only|only long[ -]term)\b|минимум\s+(?:[3-9]|полгода|три|шесть)\s*месяц|только долгосрочн",re.I)
NO_MONTH = re.compile(r"\b(?:no monthly(?:\s+rent(?:al)?s?)?(?![\w ]*(?:fee|charge))|not (?:available |offered )?(?:for )?monthly|monthly (?:rent(?:al)? )?(?:not (?:offered|available)|unavailable))\b|помесячн\w*\s+(?:аренда\s+)?не\s+(?:сда|предлож|доступ)|помесячно нельзя",re.I)
MONTH = re.compile(r"\bmonthly\b|\bper month\b|/\s*(?:month|mo|bulan|мес(?:яц)?)\b|\b(?:1|one)[ -]+month\s*(?:[:=]|(?:Rp\.?|IDR)\s*\d)|\bbulanan\b|помесячн|в месяц|(?:minimum|min)\.?\s*(?:stay|term|rental)?\s*[:=-]?\s*(?:1|one)\s*month\b",re.I)
AMOUNT = r"(?:(?:IDR|Rp\.?)\s*)?(?P<number>\d{1,3}(?:[ .,]\d{3}){2,}|\d+(?:[.,]\d+)?\s*(?:million|mill|mln|mio|juta|jt|млн|m)\b)"
YEAR_PRICE = re.compile(YEAR+r"\s*(?:(?:rent(?:al)?|rate|price|тариф|аренда|is|of|at|from)\s*)*[:=–-]?\s*"+AMOUNT,re.I)
PRICE_YEAR = re.compile(AMOUNT+r"\s*(?:IDR\s*)?(?:per\s+year|/\s*(?:year|yr|tahun)|в\s+год|за\s+год|per\s+tahun|yearly)\b",re.I)


def idr_amount(number):
    if re.search(r"[a-zа-я]",number,re.I):
        return round(float(re.match(r"[\d.,]+",number)[0].replace(",","."))*1_000_000)
    return int(re.sub(r"\D","",number))


def rental_terms(item):
    """Return the advertised second-priority term and an explicitly quoted annual price."""
    text=" ".join(str(item.get(k) or "") for k in ("author_description","note","title","price"))
    evidence=str(item.get("author_description") or text)
    annual=item.get("annual_idr")
    if annual is None:
        quote=YEAR_PRICE.search(evidence) or PRICE_YEAR.search(evidence)
        if quote and not re.match(r"\s*(?:IDR\s*)?(?:per|a|/)\s*month",evidence[quote.end():],re.I):
            annual=idr_amount(quote["number"])
    elif int(annual)<=0:raise ValueError("Годовая ставка должна быть положительной")
    if annual is not None:annual=int(annual)
    supplied=item.get("lease_term") or ""
    yearly=bool(annual or re.search(YEAR,evidence,re.I))
    if ANNUAL_ONLY.search(evidence):return "yearly",annual
    if LONG_ONLY.search(evidence):return "long",annual
    if NO_MONTH.search(evidence):return "yearly" if yearly else "long",annual
    # A monthly figure conditional on a yearly contract is not a short-stay offer.
    short_text=re.sub(r"(?:per month|monthly)\s+(?:on|with|for)\s+(?:an?\s+)?(?:yearly|annual|one.year)\b","",evidence,flags=re.I)
    short_text=re.sub(r"monthly\s+(?:instal+ments?|payments?|maintenance|cleaning|fees?)\b|(?:paid|payable|billed|cleaned) monthly","",short_text,flags=re.I)
    if MONTH.search(short_text):return "",annual
    if supplied in ("yearly","long"):return supplied,annual
    if supplied=="monthly":return "",annual
    # An aggregator can omit the monthly rate from its summary while showing it in the rent field.
    if not item.get("author_description") and item.get("monthly_idr"):
        return "",annual
    if yearly and not re.search(r"(?:no|not available for)\s+(?:yearly|annual)",evidence,re.I):
        return "yearly",annual
    return "",annual


def original_day(item, body, today):
    if item.get("published_on"):
        try:return date.fromisoformat(item["published_on"])
        except (ValueError,TypeError):return None
    relative=re.search(r"(?:опубликовано|размещено)\s+около\s+(часа|дня)\s+назад",body,re.I)
    if relative:return today-timedelta(days=int(relative[1].lower()=="дня"))
    listed=re.search(r"(?:listed|posted|опубликовано|размещено)\s+(?:(today|yesterday|сегодня|вчера)|(?:about\s+)?(\d+|a|an|one)\s*(hour|day|week|час|дн|ден|недел))",body,re.I)
    if not listed:return None
    if listed[1]:return today-timedelta(days=int(listed[1].lower() in ("yesterday","вчера")))
    count=int(listed[2]) if listed[2].isdigit() else 1
    unit=listed[3].lower()
    return today-timedelta(days=count*(7 if unit.startswith(("week","недел")) else 0 if unit.startswith(("hour","час")) else 1))


def publication_allowed(item,today,first_post=FIRST_POST):
    text=" ".join(str(item.get(k) or "") for k in ("note","title"))
    posted=original_day(item,text,today)
    if not posted or not first_post<=posted<=today:return False
    # A rounded "one week ago" label can span seven different publication dates.
    if not item.get("published_on") and re.search(r"(?:posted|listed|опубликовано|размещено)\s+(?:about\s+)?(?:\d+|a|one)\s*(?:week|недел)",text,re.I):
        return posted-timedelta(days=6)>=first_post
    return True


def classify(item,today):
    body=" ".join(str(item.get(k) or "") for k in ("title","author_description","note","price","area"))
    shared=bool(SHARED.search(body) or item.get("housing_type")=="room")
    beds=re.search(r"\b(\d+|one|two|three|four)[- ]*(?:br\b|bedroom|bed\b|спальн)",body,re.I)
    count=1 if shared else str(item.get("beds") or (beds[1].lower() if beds else ""))
    count={"one":"1","two":"2","three":"3","four":"4"}.get(count,count)
    monthly=item.get("monthly_idr")
    if monthly is None:
        price=re.search(r"(?:IDR\s*|Rp\.?\s*)?(\d+(?:[.,]\d+)?)\s*(?:million|mln|juta|jt|m\b|млн)\s*(?:IDR|рупий)?\s*(?:/\s*|per\s+|a\s+|в\s+)?(?:month|месяц|bulan)",body,re.I)
        full=re.search(r"(?:IDR|Rp\.?)\s*(\d{1,3}(?:[, .]\d{3}){2,})\s*(?:/\s*|per\s+|a\s+)?(?:month|bulan)",body,re.I)
        if full:monthly=int(re.sub(r"\D","",full[1]))
        elif price:monthly=round(float(price[1].replace(",","."))*1_000_000)
        else:
            prefixed=re.search(r"(?:\bmonthly(?: (?:rent|rental|rate|price))?|\b(?:1|one) month)\s*[:=-]?\s*"+AMOUNT,body,re.I)
            if prefixed:monthly=idr_amount(prefixed["number"])
    if monthly is not None:monthly=int(monthly)
    published=original_day(item,body,today)
    return shared,str(count),monthly,published


RUSSIAN_RENTAL_CHANNELS={"balirentll","balirental","belkin_bali_rent","balichatarenda","arendabali","rent_in_bali"}
TELEGRAM_POST=re.compile(r"https://t\.me/([a-z][a-z0-9_]{3,31})/([1-9]\d*)/?",re.I)


def russian_telegram_post(villa):
    url=villa["url"] if "url" in villa.keys() else ""
    post=TELEGRAM_POST.fullmatch(url or "")
    if not post or post[1].lower()=="hithouseapp":return ""
    text=" ".join((villa[k] or "") for k in ("source","author_description","note") if k in villa.keys())
    return url if post[1].lower() in RUSSIAN_RENTAL_CHANNELS or re.search(r"[А-Яа-яЁё]{3}",text) else ""


def russian_first_message(post,shared,price,lease_term,deadline):
    months="января февраля марта апреля мая июня июля августа сентября октября ноября декабря".split()
    date_text=f"{deadline.day} {months[deadline.month-1]}"
    who="Мы с женой и шестимесячной дочкой. Можно ли нам втроём снять эту комнату? " if shared else ""
    stay=f"Можем заехать в любой день до {date_text} включительно. "
    term="Вижу, что аренда долгосрочная. Рассмотрите срок до двух месяцев с возможностью продления?" if lease_term else "Можно ли снять на срок до двух месяцев с возможностью продления?"
    cost=f"Какие обязательные расходы идут сверх {price:,} IDR в месяц?".replace(","," ") if price and not lease_term else "Сколько будет стоить месяц со всеми обязательными расходами?"
    return (f"Здравствуйте! Пишу по вашему объявлению {post}\n\n"+who+stay+term+" "+cost+
            " Пришлите, пожалуйста, точку на карте. Слышно ли рядом дорогу или стройку?")


def first_message(villa,shared,price,lease_term="",move_in_by=LAST_DAY):
    post=russian_telegram_post(villa)
    if post:return russian_first_message(post,shared,price,lease_term,move_in_by)
    ref=villa["url"] or villa["title"]
    greeting="Hi! We liked the room in your listing." if shared else "Hi! We liked your place."
    area=villa["area"] if "area" in villa.keys() else ""
    if area in AREAS:
        kind="room" if shared else "place"
        greeting=f"Hi! We saw your {kind} in {area} and would like to know more."
    if not lease_term and price is not None and area in AREAS and not shared:
        rate_m=f"{price/1_000_000:g}"
        greeting=f"Hello! We liked your place in {area}, listed at IDR {rate_m} million per month."
    family=" My wife and I would be staying with our six-month-old daughter. Would the three of us be welcome in this room?" if shared else ""
    deadline=f"{move_in_by:%B} {move_in_by.day}"
    if lease_term:
        listed="a yearly lease" if lease_term=="yearly" else "a longer lease"
        return (greeting+" "+ref+family+f" I saw you’re offering {listed}. Would you consider a shorter stay? "
                f"We can move in any time from now through {deadline} and stay for up to two full months, possibly longer. "
                "What monthly price would work, including any required extras? Could you send a map pin and let us know "
                "if there’s any road or construction noise nearby? Thanks!")
    rate=" What’s the monthly rent, and are there any required extras?" if price is None else " Are there any required extras on top of the monthly rent?"
    dates=f" We can move in any time from now through {deadline}. Is the place available for up to two full months with the option to extend?"
    location=" Could you share a map pin and let us know about any road or construction noise nearby?"
    questions=(dates+rate+location,dates+location+rate)
    return greeting+" "+ref+family+questions[sum(ref.encode())%2]+" Thanks!"
