"""Recover bilateral viewing agreements from observed personal conversations."""
import calendar
import re
from datetime import date, datetime, time, timedelta
from itertools import groupby

from core import BALI, change, uid, visit_contact


VISIT = re.compile(r"\b(?:view(?:ing|ed)?|visit|meet(?:ing)?|see you|просмотр\w*|посмотреть|встреч\w*|встрет\w*|увидимся)\b", re.I)
AGREED = re.compile(r"\b(?:see you|confirmed|booked (?:the |your )?viewing|works for (?:me|us)|that works|договорились|подтверждаю|увидимся|до встречи)\b", re.I)
WAIT = re.compile(r"\b(?:if|maybe|might|not|awaiting|pending|once|need to (?:ask|check)|(?:will|[’']ll) (?:pass|ask|check|confirm)|for confirmation|пока|уточню|если)\b", re.I)
CANCEL = re.compile(r"\b(?:cancel(?:led|ed)? (?:our |the |this )?(?:visit|viewing|appointment)|(?:visit|viewing|appointment) (?:is |was |has been )?cancel(?:led|ed)|(?:can[’']t|cannot|won[’']t) (?:come|make it)|отменяем просмотр|просмотр отмен[её]н)\b", re.I)
SHORT_ASSENT = re.compile(r"(?:yes|sure|okay|ok|sounds good|perfect|да|хорошо|подходит|отлично)[ .,!👍😊🙏]*", re.I)
OTHER_TOPIC = re.compile(r"\b(?:check[ -]?in|move[ -]?in|deposit|payment|rent starts|заезд|оплат\w*)\b", re.I)
OPEN_TIME = re.compile(r"\b(?:after|before|between|around|or|после|около|или)\b|\d\s*[-–]\s*\d", re.I)
CLOCK = re.compile(r"\b(?:(?:(?:at|в)\s+)?(\d{1,2})[:.](\d\d)\s*(am|pm)?|(?:(?:at|в)\s+)?(\d{1,2})\s*(am|pm)|(?:at|в)\s+(\d{1,2}))\b", re.I)
MONTHS = {name.lower(): i for i, name in enumerate(calendar.month_name) if i}
NAMED_DAY = re.compile(r"\b(\d{1,2})\s+(" + "|".join(MONTHS) + r")(?:\s+(20\d\d))?\b", re.I)
ARRIVAL_RANGE = re.compile(r"\b(\d{1,2})(?:[:.](\d\d))?\s*(am|pm)?\s*[-–—]\s*(\d{1,2})(?:[:.](\d\d))?\s*(am|pm)?\b", re.I)
HOST_MEETS = re.compile(r"\bwill meet you\b", re.I)


def viewing_day(body, stamp):
    if re.search(r"\b(?:tom{1,2}or{1,2}ow|завтра)\b", body, re.I):
        return stamp.date() + timedelta(days=1)
    if re.search(r"\b(?:today|сегодня)\b", body, re.I):
        return stamp.date()
    iso = re.search(r"\b20\d\d-\d\d-\d\d\b", body)
    named = NAMED_DAY.search(body)
    try:
        if iso:
            return date.fromisoformat(iso[0])
        if named:
            month = MONTHS[named[2].lower()]
            year = int(named[3] or (stamp.year + (stamp.month == 12 and month == 1)))
            return date(year, month, int(named[1]))
    except ValueError:
        return None


def viewing_time(body):
    matches = list(CLOCK.finditer(body))
    if len(matches) != 1 or OPEN_TIME.search(re.sub(r"\b20\d\d-\d\d-\d\d\b", "", body)):
        return None
    m = matches[0]
    hour, minute = int(m[1] or m[4] or m[6]), int(m[2] or 0)
    meridiem = (m[3] or m[5] or "").lower()
    if meridiem:
        if not 1 <= hour <= 12:
            return None
        hour = hour % 12 + (12 if meridiem == "pm" else 0)
    if hour < 24 and minute < 60:
        return time(hour, minute)


def requested_window(body, day, windows):
    """Resolve a stated arrival range only against an existing window in this chat."""
    if not windows or not day or not re.search(r"\b(?:will|can|shall|[’']ll)\s+(?:come|arrive|be there)\b",body,re.I):
        return None
    ranges=list(ARRIVAL_RANGE.finditer(body))
    if len(ranges)!=1:
        return None
    h1,m1,period1,h2,m2,period2=ranges[0].groups()
    def matches(value,hour,minute,period):
        h=int(hour)
        hours={h}
        if period:
            hours={h%12+(12 if period.lower()=="pm" else 0)} if 1<=h<=12 else set()
        elif 1<=h<=12:
            hours={h%12,h%12+12}
        return value.hour in hours and value.minute==int(minute or 0)
    options=[(start,end) for start,end in windows if start.date()==day and end.date()==day
             and matches(start,h1,m1,period1) and matches(end,h2,m2,period2)]
    return options[0] if len(options)==1 else None


def agreement(rows, windows=()):
    """Recover an agreed exact time or a previously recorded arrival window."""
    day = anchor = previous = candidate = confirmed = None
    direct_reply = False
    for row in rows:
        body = row["body"]
        stamp = datetime.fromisoformat(row["stamp"]).astimezone(BALI)
        side = row["direction"]
        if previous and stamp - previous > timedelta(hours=12):
            day = candidate = anchor = None
            direct_reply = False
        previous = stamp
        if CANCEL.search(body) and "?" not in body and not re.search(r"\bif\b", body, re.I):
            confirmed = day = candidate = anchor = None
            direct_reply = False
            continue
        if VISIT.search(body):
            anchor = stamp
        if not anchor or stamp - anchor > timedelta(hours=12):
            continue
        explicit_day = viewing_day(body, stamp)
        if explicit_day:
            day = explicit_day
        window = requested_window(body,day,windows) if side=="out" else None
        if window and not OTHER_TOPIC.search(body) and not WAIT.search(body):
            candidate=(side,*window)
            direct_reply=True
            continue
        when = viewing_time(body)
        slot = datetime.combine(day, when, BALI) if day and when else None
        tentative = WAIT.search(body) or OPEN_TIME.search(re.sub(r"\b20\d\d-\d\d-\d\d\b", "", body))
        if tentative:
            # A pending-owner acknowledgement is not the other party's acceptance.
            if candidate and candidate[2] and OPEN_TIME.search(body) and CLOCK.search(body):
                candidate = None
            direct_reply = False
            continue
        if OTHER_TOPIC.search(body) and not VISIT.search(body):
            candidate = None
            continue
        host_confirmed = candidate and candidate[2] and HOST_MEETS.search(body) and re.search(r"\b(?:villa|viewing|visit)\b",body,re.I)
        accepted = "?" not in body and (AGREED.search(body) or host_confirmed or (direct_reply and SHORT_ASSENT.fullmatch(body.strip())))
        if candidate and candidate[0] != side and accepted:
            if (slot == candidate[1] or ((direct_reply or host_confirmed) and not slot and not CLOCK.search(body)
                    and (not explicit_day or explicit_day == candidate[1].date()))):
                confirmed = (candidate[1], row["id"], candidate[2] if not slot else None)
        if slot:
            candidate = (side, slot, None)
            direct_reply = True
        elif not accepted and not explicit_day and not VISIT.search(body):
            # A subsequent bare acknowledgement may now relate to a different topic.
            direct_reply = False
    return confirmed


def reconcile_chat_viewings(db, channel=None, thread=None, clock=None):
    clock = clock or datetime.now(BALI)
    rows = db.execute("""SELECT m.* FROM messages m JOIN villas v ON v.id=m.villa
        JOIN threads t USING(villa,channel,thread) LEFT JOIN search_cards c ON c.villa=v.id
        WHERE m.channel IN ('whatsapp','messenger','telegram') AND m.direction IN ('in','out') AND v.closed=0
        AND coalesce(c.review,'')!='rejected' AND v.offer_review!='skipped'
        AND (? IS NULL OR m.channel=?) AND (? IS NULL OR m.thread=?)
        ORDER BY m.villa,m.channel,m.thread,m.stamp,m.rowid""", (channel,channel,thread,thread))
    for (vid, medium, address), history in groupby(rows, lambda r: (r["villa"],r["channel"],r["thread"])):
        windows=[(datetime.fromisoformat(r["start"]),datetime.fromisoformat(r["end"])) for r in db.execute(
            """SELECT p.start,w.end FROM proposals p JOIN visit_arrival_windows w ON w.proposal=p.id
            JOIN visit_contacts c ON c.proposal=p.id WHERE p.villa=? AND c.channel=? AND c.thread=?
            AND p.state IN ('reserved','confirmed')""",(vid,medium,address))]
        result = agreement(history,windows)
        start = result[0].isoformat(timespec="minutes") if result and result[0] > clock else None
        previous = db.execute("""SELECT p.* FROM proposals p JOIN chat_viewing_evidence e ON e.proposal=p.id
            JOIN visit_contacts c ON c.proposal=p.id
            WHERE p.villa=? AND c.channel=? AND e.thread=? AND p.state='confirmed' AND julianday(p.start)>julianday(?)""",
            (vid,medium,address,clock.isoformat())).fetchall()
        for p in previous:
            if datetime.fromisoformat(p["start"]) != (result[0] if result else None):
                db.execute("UPDATE proposals SET state='revoked',detail='Договорённость в переписке изменилась' WHERE id=?", (p["id"],))
                change(db, vid, "Уточнить время просмотра", visit="waiting")
        if not start:
            continue
        v = db.execute("SELECT * FROM villas WHERE id=?", (vid,)).fetchone()
        p = db.execute("""SELECT * FROM proposals WHERE villa=? AND julianday(start)=julianday(?)
            ORDER BY state='confirmed' DESC,rowid DESC LIMIT 1""", (vid, start)).fetchone()
        if not p:
            p = db.execute("""SELECT p.* FROM proposals p JOIN visit_arrival_windows w ON w.proposal=p.id
                JOIN visit_contacts c ON c.proposal=p.id WHERE p.villa=? AND p.state='reserved'
                AND c.channel=? AND c.thread=? AND julianday(?) BETWEEN julianday(p.start) AND julianday(w.end)
                ORDER BY p.start DESC LIMIT 1""", (vid,medium,address,start)).fetchone()
        if p and p["state"] in ("declined","revoked","reschedule","cancelled"):
            continue
        if p and p["state"] == "confirmed":
            if v["visit"] not in ("confirmed","confirmed_existing"):
                change(db, vid, "Встреча подтверждена в переписке", visit="confirmed")
            if not p["pin"] and v["pin"]:
                db.execute("UPDATE proposals SET pin=? WHERE id=?", (v["pin"], p["id"]))
            continue
        pid = p["id"] if p else uid(medium+"-viewing",vid,address,start)
        if p:
            evidence=db.execute("SELECT body FROM messages WHERE id=?",(result[1],)).fetchone()
            detail=evidence["body"] if result[2] else "Подтверждено в переписке"
            db.execute("""UPDATE proposals SET start=?,state='confirmed',pin=coalesce(nullif(pin,''),?),detail=?
                WHERE id=?""", (start,v["pin"] or "",detail,pid))
            if not result[2]:
                db.execute("DELETE FROM visit_arrival_windows WHERE proposal=?", (pid,))
        else:
            db.execute("""INSERT INTO proposals(id,villa,start,pin,state,detail)
                VALUES(?,?,?,?,'confirmed','Подтверждено в переписке')""", (pid, vid, start, v["pin"] or ""))
        visit_contact(db,pid,vid,medium,address)
        db.execute("INSERT OR REPLACE INTO chat_viewing_evidence VALUES(?,?,?)", (pid,address,result[1]))
        change(db, vid, "Встреча подтверждена в переписке", visit="confirmed")


def reconcile_whatsapp(db, thread=None, clock=None):
    reconcile_chat_viewings(db,"whatsapp",thread,clock)
