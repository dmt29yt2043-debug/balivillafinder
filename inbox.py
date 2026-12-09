"""Villa inbox, manual edits and on-demand reads of known WhatsApp contacts on this Mac."""
import contextlib
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
import re
import sqlite3

from core import BALI, RENTED_STATUS, bind, change, ingest, log, mark_rented, now, put, setting, telegram_recipient, uid

WA_FOLDER = Path.home() / "Library/Group Containers/group.net.whatsapp.WhatsApp.shared"
APPLE_EPOCH = datetime(2001, 1, 1, tzinfo=timezone.utc)
STATUS = {"available":"Свободна", "unknown":"Уточняется", "unavailable":"Недоступна", "unsuitable":"Не подошла", "rented":RENTED_STATUS}
THREAD_URL = re.compile(r"^https://(?:www\.)?(?:facebook\.com/messages|messenger\.com)/(?:e2ee/)?t/[\w.-]+/?$")
PHONE = re.compile(r"\d{7,15}")

def viewing_questions(db):
    rows=db.execute("""SELECT m.villa,m.body FROM villas v JOIN messages m ON m.rowid=(
        SELECT r.rowid FROM messages r WHERE r.villa=v.id ORDER BY r.stamp DESC,r.rowid DESC LIMIT 1)
        WHERE v.offer_review='accepted' AND v.closed=0 AND m.direction='in'
        AND v.visit NOT IN ('confirmed','confirmed_existing','recorded','reserved')""")
    return {r["villa"]:r["body"] for r in rows if re.search(
        r"\b(what time|which time|when (?:can|could|would|are) you|does .{0,28} work for you|please confirm.{0,22}(?:time|viewing))\b",
        r["body"],re.I)}

def set_status(db, vid, status):
    if status not in STATUS: raise ValueError("Выберите статус из списка")
    v = db.execute("SELECT * FROM villas WHERE id=?", (vid,)).fetchone()
    if not v: raise ValueError("Вилла не найдена")
    db.execute("UPDATE villas SET manual_at=? WHERE id=?", (now(),vid))
    if status=="rented":
        mark_rented(db,vid)
        log(db,"Статус",v["title"][:80]+" · "+RENTED_STATUS)
        return
    closed = status in ("unsuitable", "unavailable")
    change(db,vid,"Вручную · "+STATUS[status],available=status,closed=int(closed))
    if closed:
        db.execute("UPDATE drafts SET state='superseded' WHERE villa=? AND state IN ('armed','queued','login_wait','draft')",(vid,))
        db.execute("UPDATE proposals SET state='revoked',detail=? WHERE villa=? AND state IN ('offered','reserved','recorded','calendar_pending','confirmed')",(STATUS[status],vid))
        db.execute("UPDATE villas SET visit='cancelled' WHERE id=? AND visit!='none'",(vid,))
        put(db,"pending_time:"+vid,"")
    log(db,"Статус",v["title"][:80]+" · "+STATUS[status])

def contacts(db,vid,demo=False):
    return [dict(r) for r in db.execute("SELECT channel,thread FROM threads WHERE villa=? ORDER BY channel DESC,thread",(vid,)) if
            (r["channel"]=="whatsapp" and (PHONE.fullmatch(r["thread"]) or (demo and r["thread"].startswith("demo-")))) or
            (r["channel"]=="telegram" and telegram_recipient(r["thread"])) or
            (r["channel"]=="messenger" and (THREAD_URL.fullmatch(r["thread"]) or re.fullmatch(r"https://www\.facebook\.com/(?:marketplace/item/\d+|groups/[^/]+/(?:posts|permalink)/\d+)/?",r["thread"])))]

def displayed_messages(db, messages):
    # A browser receipt and the Mac archive can describe the same WhatsApp send.
    # Keep the real archive entry, including if two genuine messages share their text.
    synthetic={uid("whatsapp",r["thread"],"panel-observed:"+r["id"]) for r in
               db.execute("SELECT id,thread FROM drafts WHERE channel='whatsapp' AND state='sent'")}
    native={}
    for m in messages:
        if m["channel"]=="whatsapp" and m["direction"]=="out" and m["id"] not in synthetic:
            native.setdefault((m["thread"],m["body"]),[]).append(datetime.fromisoformat(m["stamp"]))
    return [m for m in messages if m["id"] not in synthetic or not any(
        abs((stamp-datetime.fromisoformat(m["stamp"])).total_seconds())<300
        for stamp in native.get((m["thread"],m["body"]),()))]


def inquiry_statuses(db, villa=None):
    """Use the first availability request as the lower bound for this property's replies."""
    rows=db.execute("""WITH inquiries AS (
        SELECT d.*,r.error,r.observed,row_number() OVER (
            PARTITION BY d.villa ORDER BY d.stamp DESC,d.rowid DESC) AS position
        FROM drafts d JOIN manual_replies r USING(id) JOIN villas v ON v.id=d.villa
        JOIN search_cards c ON c.villa=v.id LEFT JOIN browser_outreach j ON j.id=d.id
        WHERE c.review='contacted' AND (? IS NULL OR c.villa=?) AND
        (j.inquiry=1 OR (j.id IS NULL AND v.url!='' AND instr(d.body,v.url)>0 AND
          (d.body LIKE '%two full months%' OR d.body LIKE '%December 17%'))))
        SELECT i.villa,i.id,i.state,i.body,i.error,i.stamp,i.channel,i.thread,
               m.body AS reply,m.stamp AS replied_at,
               latest.direction AS last_direction,latest.body AS last_body,latest.stamp AS last_stamp,
               (m.id IS NOT NULL AND latest.direction='in') AS needs_reply FROM inquiries i LEFT JOIN messages m ON m.rowid=(
            SELECT x.rowid FROM messages x WHERE x.villa=i.villa AND x.direction='in'
            AND x.channel=i.channel AND x.thread=i.thread AND x.stamp>=i.stamp
            AND (i.state='sent' OR i.observed!='') ORDER BY x.stamp DESC,x.rowid DESC LIMIT 1)
        LEFT JOIN messages latest ON latest.rowid=(
            SELECT x.rowid FROM messages x WHERE x.villa=i.villa AND x.channel=i.channel AND x.thread=i.thread
            AND x.direction IN ('in','out') AND x.stamp>=i.stamp
            AND (i.state='sent' OR i.observed!='') ORDER BY x.stamp DESC,x.rowid DESC LIMIT 1)
        WHERE i.position=1""",(villa,villa))
    result={r["villa"]:dict(r) for r in rows}
    # Include the user's submitted reply while the browser is still delivering it.
    # Unsubmitted suggestions never enter manual_replies.
    for r in db.execute("""SELECT d.villa,d.channel,d.thread,d.stamp,d.state,d.body FROM drafts d
            JOIN manual_replies r USING(id)
            WHERE (? IS NULL OR d.villa=?) AND d.state NOT IN ('draft','superseded')
            AND r.observed='' ORDER BY d.stamp,d.rowid""",(villa,villa)):
        contact=result.get(r["villa"])
        if not contact or not contact["reply"] or (r["channel"],r["thread"])!=(contact["channel"],contact["thread"]):continue
        if datetime.fromisoformat(r["stamp"])<datetime.fromisoformat(contact["last_stamp"]):continue
        contact.update(last_direction="out",last_body=r["body"],last_stamp=r["stamp"],
                       delivery_state=r["state"],needs_reply=0)
    return result


def detail(db,vid,demo=False):
    villa=db.execute("SELECT personal_note,available,next_step FROM villas WHERE id=?",(vid,)).fetchone()
    if not villa: raise ValueError("Вилла не найдена")
    messages=[dict(r) for r in db.execute("""SELECT m.* FROM messages m WHERE villa=? OR (villa IS NULL AND EXISTS
        (SELECT 1 FROM threads t WHERE t.villa=? AND t.channel=m.channel AND t.thread=m.thread))
        ORDER BY julianday(m.stamp),m.rowid""",(vid,vid))]
    replies=[dict(r) for r in db.execute("""SELECT d.id,d.channel,d.thread,d.body,d.state,d.stamp,r.error,r.observed
       FROM drafts d JOIN manual_replies r ON r.id=d.id WHERE d.villa=? ORDER BY julianday(d.stamp),d.rowid""",(vid,))]
    card=db.execute("SELECT shared,monthly_idr,review,lease_term FROM search_cards WHERE villa=?",(vid,)).fetchone()
    preview=""
    if card and card["review"]=="contacted" and replies and replies[-1]["state"] in ("failed","expired","superseded"):
        from search_profile import criteria, first_message
        deadline=date.fromisoformat(criteria(db)["move_in_by"])
        preview=first_message(db.execute("SELECT * FROM villas WHERE id=?",(vid,)).fetchone(),card["shared"],card["monthly_idr"],card["lease_term"],deadline)
    inquiry_key=uid("manual-reply",vid,uid("availability",vid,setting(db,"run_id")))
    retry=next((r["id"] for r in replies if r["id"]==inquiry_key and r["state"] in ("failed","expired") and not r["observed"]),None)
    return dict(contact=inquiry_statuses(db,vid).get(vid),messages=displayed_messages(db,messages),replies=replies,retry_inquiry=retry if setting(db,"search_chat") else None,routes=contacts(db,vid,demo),personal_note=villa["personal_note"],available=villa["available"],next_step=villa["next_step"],review=card["review"] if card else None,inquiry_preview=preview)

def save_personal_note(db,vid,text,previous):
    if not isinstance(text,str) or not isinstance(previous,str):
        raise ValueError("Нужен текст заметки")
    text=text.strip()
    updated=db.execute("UPDATE villas SET personal_note=? WHERE id=? AND personal_note IN (?,?)",
                       (text,vid,previous,text)).rowcount
    row=db.execute("SELECT personal_note FROM villas WHERE id=?",(vid,)).fetchone()
    if not row:raise ValueError("Вилла не найдена")
    return {"saved":bool(updated),"personal_note":row["personal_note"]}

def review_offer(db,vid,choice):
    if choice not in ("accepted","skipped"):raise ValueError("Неизвестное решение")
    villa=db.execute("SELECT * FROM villas WHERE id=?",(vid,)).fetchone()
    if not villa:raise ValueError("Вилла не найдена")
    if villa["offer_review"]==choice:return {"state":choice}
    if villa["closed"] or villa["offer_review"]!="pending":raise ValueError("Предложение уже обработано")
    db.execute("UPDATE villas SET offer_review=? WHERE id=?",(choice,vid))
    if choice=="skipped":
        set_status(db,vid,"unsuitable")
    elif not db.execute("SELECT 1 FROM proposals WHERE villa=? AND julianday(start)>=julianday('now') AND state IN ('offered','confirmed','reserved','recorded','calendar_pending')",(vid,)).fetchone():
        from core import draft
        msg=db.execute("SELECT id FROM messages WHERE villa=? AND direction='in' ORDER BY stamp DESC LIMIT 1",(vid,)).fetchone()
        identity=villa["url"] or villa["ref"] or villa["pin"]
        draft(db,vid,"Запрос просмотра","Thank you for suggesting this villa! "+(identity+" " if identity else "")+"When would be a good time to view it?",msg[0] if msg else "selected-offer")
    log(db,"Согласование","Выбрано для просмотра" if choice=="accepted" else "Предложение пропущено")
    prepared=db.execute("SELECT body,channel,thread FROM drafts WHERE villa=? AND purpose='Запрос просмотра' AND state='draft' ORDER BY rowid DESC LIMIT 1",(vid,)).fetchone()
    return {"state":choice,"draft":dict(prepared) if prepared else None}

def reject(db,kind,subject,comment,expected):
    if kind not in ("offer","viewing") or not isinstance(comment,str) or len(comment)>4000:
        raise ValueError("Проверьте решение и комментарий (до 4000 знаков)")
    old=db.execute("SELECT comment FROM rejections WHERE kind=? AND subject=?",(kind,subject)).fetchone()
    if old:
        if old[0]!=comment.strip():raise ValueError("Решение уже сохранено с другим комментарием")
        return
    if kind=="offer":
        v=db.execute("SELECT * FROM villas WHERE id=?",(subject,)).fetchone()
        if not v or v["closed"] or v["offer_review"]!=expected:
            raise ValueError("Предложение изменилось. Обновите панель")
        if expected=="pending":
            review_offer(db,subject,"skipped")
        elif expected=="accepted" and subject in viewing_questions(db):
            db.execute("UPDATE villas SET offer_review='skipped' WHERE id=?",(subject,))
            set_status(db,subject,"unsuitable")
        else:raise ValueError("Предложение уже обработано")
        vid=subject
    else:
        p=db.execute("SELECT * FROM proposals WHERE id=?",(subject,)).fetchone()
        if not p or p["state"]!=expected or expected not in ("offered","reserved","calendar_pending","recorded","confirmed"):
            raise ValueError("Статус просмотра изменился. Обновите панель")
        vid=p["villa"]
        db.execute("UPDATE proposals SET state='declined' WHERE id=?",(subject,))
        change(db,vid,"Просмотр отклонён",visit="declined")
        db.execute("UPDATE drafts SET state='superseded' WHERE villa=? AND purpose='Подтверждение' AND state IN ('armed','queued','login_wait','draft')",(vid,))
        log(db,"Согласование","Просмотр отклонён · "+p["start"])
    db.execute("INSERT INTO rejections(kind,subject,villa,comment,stamp) VALUES(?,?,?,?,?)",
               (kind,subject,vid,comment.strip(),now()))

def confirm_viewing(db,pid,demo=False,google=None):
    from services import VISIT,assess
    from core import confirmed_by_receipt
    p=db.execute("""SELECT p.*,c.channel,c.thread FROM proposals p JOIN visit_contacts c ON c.proposal=p.id
        JOIN search_cards s ON s.villa=p.villa WHERE p.id=? AND s.review='contacted'""",(pid,)).fetchone()
    if not p:return None
    if p["state"]!="offered":return {"state":p["state"]}
    start=datetime.fromisoformat(p["start"])
    if start<=datetime.now(BALI):raise ValueError("Время просмотра уже прошло")
    if db.execute("SELECT 1 FROM windows LIMIT 1").fetchone():
        assess(db,p,google)
    else:
        end=start+timedelta(minutes=VISIT)
        for other in db.execute("SELECT start FROM proposals WHERE id<>? AND state IN ('reserved','confirmed','recorded','calendar_pending')",(pid,)):
            at=datetime.fromisoformat(other[0])
            if start<at+timedelta(minutes=VISIT) and end>at:raise ValueError("В это время уже есть просмотр")
        if google and google.busy(start,end):raise ValueError("Google Календарь занят")
    phrase="Thanks! We confirm the viewing on "+start.strftime("%B %d at %H:%M")+" Bali time. See you there!"
    key=queue_reply(db,p["villa"],p["channel"],p["thread"],phrase,uid("confirm-viewing",pid),demo)
    db.execute("INSERT INTO viewing_confirmations VALUES(?,?)",(pid,key))
    db.execute("UPDATE proposals SET state='reserved',detail='Ожидаем подтверждения отправки' WHERE id=?",(pid,))
    change(db,p["villa"],"Подтверждение отправляется",visit="reserved")
    if demo:confirmed_by_receipt(db,key)
    return {"state":"confirmed" if demo else "reserved","id":key,"channel":p["channel"]}


def queue_reply(db,vid,channel,thread,body,nonce,demo=False):
    body=body.strip()
    if not 0<len(body)<=4000 or not re.fullmatch(r"[\w-]{12,80}",nonce): raise ValueError("Введите ответ до 4000 знаков")
    if {"channel":channel,"thread":thread} not in contacts(db,vid,demo):raise ValueError("Этот диалог не привязан к вилле")
    key=uid("manual-reply",vid,nonce)
    old=db.execute("SELECT * FROM drafts WHERE id=?",(key,)).fetchone()
    if old:
        if (old["channel"],old["thread"],old["body"])!=(channel,thread,body):raise ValueError("Изменился текст или получатель")
        return key
    stamp=now()
    db.execute("""INSERT INTO drafts(id,villa,channel,thread,purpose,body,stamp,state) VALUES(?,?,?,?,?,?,?,?)""",
               (key,vid,channel,thread,"Ответ из карточки",body,stamp,"sent" if demo else "armed"))
    db.execute("INSERT INTO manual_replies(id,expires) VALUES(?,?)",(key,(datetime.now(BALI)+timedelta(minutes=3)).isoformat()))
    if demo:
        obs=ingest(db,dict(villa=vid,channel=channel,thread=thread,direction="out",stamp=stamp,body=body,external_id=key),history=True)
        db.execute("UPDATE manual_replies SET observed=? WHERE id=?",(obs,key))
    return key

def expire(db):
    cutoff=now()
    db.execute("""UPDATE drafts SET state='expired' WHERE state IN ('armed','queued') AND id IN (SELECT id FROM manual_replies WHERE expires<?)""",(cutoff,))
    db.execute("""UPDATE drafts SET state='uncertain' WHERE state='inflight' AND id IN (SELECT id FROM manual_replies WHERE expires<?)""",(cutoff,))

def readonly(path):
    return sqlite3.connect(path.as_uri()+"?mode=ro",uri=True,timeout=3)

def archive_read(phones,since,folder=WA_FOLDER):
    records={}; missing=[]
    with contextlib.closing(readonly(folder/"ChatStorage.sqlite")) as archive, contextlib.ExitStack() as stack:
        media={r[1] for r in archive.execute("PRAGMA table_info(ZWAMEDIAITEM)")}
        has_pin={"Z_PK","ZLATITUDE","ZLONGITUDE"}<=media and any(r[1]=="ZMEDIAITEM" for r in archive.execute("PRAGMA table_info(ZWAMESSAGE)"))
        aliases=None
        try: aliases=stack.enter_context(contextlib.closing(readonly(folder/"LID.sqlite")))
        except sqlite3.Error: pass
        for phone in phones:
            if not PHONE.fullmatch(phone): missing.append(phone);continue
            jids={phone+"@s.whatsapp.net"}
            if aliases:
                try:
                    for (lid,) in aliases.execute("SELECT ZLID FROM ZWAPHONENUMBERLIDPAIR WHERE ZPHONENUMBER IN (?,?)",(phone,phone+"@s.whatsapp.net")):
                        if lid:jids.add(str(lid) if "@" in str(lid) else str(lid)+"@lid")
                except sqlite3.OperationalError: aliases=None
            marks=",".join("?" for _ in jids)
            sessions=[r[0] for r in archive.execute(f"""SELECT Z_PK FROM ZWACHATSESSION WHERE ZGROUPINFO IS NULL AND
                 (ZCONTACTJID IN ({marks}) OR ZCONTACTIDENTIFIER IN ({marks}))""",(*jids,*jids))]
            if not sessions:missing.append(phone);continue
            rows=[]
            for session in sessions:
                coords="p.ZLATITUDE,p.ZLONGITUDE" if has_pin else "NULL,NULL"
                join="LEFT JOIN ZWAMEDIAITEM p ON p.Z_PK=m.ZMEDIAITEM AND m.ZMESSAGETYPE=5" if has_pin else ""
                for pk,stanza,sent,ts,body,kind,lat,lon in archive.execute(f"""SELECT m.Z_PK,m.ZSTANZAID,m.ZISFROMME,m.ZMESSAGEDATE,m.ZTEXT,m.ZMESSAGETYPE,{coords}
                    FROM ZWAMESSAGE m {join} WHERE m.ZCHATSESSION=? AND m.ZMESSAGEDATE>=? ORDER BY m.ZMESSAGEDATE,m.Z_PK""",(session,(since-APPLE_EPOCH).total_seconds())):
                    body=(body or "").strip()
                    if kind==5 and lat is not None and lon is not None and -90<=lat<=90 and -180<=lon<=180 and (lat or lon):
                        body=(body+"\n" if body else "[Геопозиция] ") + f"{lat:.6f}, {lon:.6f}"
                    if not body:
                        body={1:"[Фото]",2:"[Видео]",3:"[Аудио]",4:"[Контакт]",5:"[Геопозиция]",8:"[Документ]",15:"[Стикер]"}.get(kind,"")
                    if not body or kind in (10,26,28,59,66):continue
                    rows.append(dict(channel="whatsapp",thread=phone,external_id="wa:"+str(stanza or f"mac-{pk}"),direction="out" if sent else "in",
                                     stamp=(APPLE_EPOCH+timedelta(seconds=ts)).astimezone(BALI).isoformat(timespec="seconds"),body=body))
            records[phone]=rows
    return records,missing

def historical(db,m):
    # A dated spreadsheet snapshot already includes the decisions made that day.
    day=setting(db,"sheet_read")
    if not day or m["stamp"][:10]>day[:10]:return False
    return bool(db.execute("""SELECT 1 FROM threads t JOIN villas v ON v.id=t.villa
                              WHERE t.channel=? AND t.thread=? AND v.sheetrow IS NOT NULL AND coalesce(v.sheet_status,'')<>''""",(m["channel"],m["thread"])).fetchone())
