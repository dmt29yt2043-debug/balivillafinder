#!/usr/bin/env python3
"""Villa pipeline on localhost. Usage: python3 app.py [serve|doctor|demo|export]."""
import argparse
import contextlib
import csv
import gzip
import hmac
import io
import json
import os
import re
import secrets
import sqlite3
import sys
import threading
from datetime import date, datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from core import *
from demo import seed
from gallery import PHOTO_LIMIT, photo_preview, image_type, photo_index, video_cover
from listing_maps import save_capture
from screenshots import recognize, save_review
from delivery import enabled, lease, report
import inbox
import refresh
import sender
import market
import search_profile
import mobile_access
import search_progress
import source_intake
import search_dispatch
import update_schedule
import outreach
import preview_sync
from service_limits import restriction
from map_links import expand_pin
from run_control import batch_items, set_running
from inputs import SheetSync, scan_sources, whatsapp_export, due_sources, facebook_source, save_source, store_results
from services import Google, Telegram, RemoteError, assess, decision, read_config, reconcile_calendar, save_json, windows

BASE=Path(__file__).resolve().parent

def ui_revision():
    assets=(BASE/"web").iterdir()
    versions=[(p.name,p.stat().st_mtime_ns) for p in assets if p.suffix in (".html",".js",".css")]
    return uid(sorted(versions))


def search_tasks():
    """Read the assignment agreed with the owner, including later edits to its rules."""
    try:
        document = (BASE / "Новый поиск.md").read_text(encoding="utf-8")
    except FileNotFoundError:
        return []
    section = document.partition("## Какие объявления отбирать\n")[2].split("\n## ", 1)[0]
    groups = []
    for line in section.splitlines():
        if line.startswith("### "):
            groups.append({"title": line[4:].strip(), "rules": []})
        elif line.startswith("- ") and groups:
            groups[-1]["rules"].append(line[2:].strip())
    return groups

LOCK=threading.RLock()
JOBS=("Поиск","Отправка","Переписка","Переговоры","Согласование","Календарь")
PORT=8766

class App:
    def __init__(self,root):
        self.outbox_ready=threading.Event()
        self.root=Path(root);self.root.mkdir(parents=True,exist_ok=True,mode=0o700)
        self.token_path=self.root/"bridge.key"
        if not self.token_path.exists():
            with open(self.token_path,"x",opener=lambda fn,flags:os.open(fn,flags,0o600)) as f:f.write(secrets.token_urlsafe(32))
        self.bridge=self.token_path.read_text().strip()
        for mode in ("work","demo"):
            with self.db(mode) as db:
                if setting(db,"initialized") and not setting(db,"personal_viewings_reconciled"):
                    from chat_viewings import reconcile_chat_viewings
                    reconcile_chat_viewings(db)
                    put(db,"personal_viewings_reconciled","1")
                if mode=="work" and not setting(db,"run_controls_initialized"):
                    set_running(db, False)
                    put(db,"run_controls_initialized","1")
                if setting(db,"initialized"):continue
                if mode=="demo":seed(db)
                else:
                    snapshot=self.root/"sheet-snapshot.json"
                    if snapshot.exists():
                        data=json.loads(snapshot.read_text())
                        import_sheet(db,data["rows"],data["colors"])
                        for m in data.get("meetings",[]):
                            vid=uid("villa",clean_url(m["url"]))
                            if db.execute("SELECT 1 FROM villas WHERE id=?",(vid,)).fetchone():
                                pid=uid("baseline",vid,m["day"])
                                db.execute("INSERT OR IGNORE INTO proposals(id,villa,start,pin,state,detail) VALUES(?,?,?,?,'reserved','Ранее согласовано в переписке')",(pid,vid,m["day"],m["pin"]))
                                db.execute("UPDATE villas SET visit='confirmed_existing',pin=?,title=? WHERE id=?",(m["pin"],m["title"],vid))
                        put(db,"sheet_read",data["captured"])
                put(db,"initialized","1")
        snapshot=self.root/"sheet-snapshot.json"
        if snapshot.exists():
            with self.db("work") as db:
                if setting(db,"fresh_search_from"):return
                for m in json.loads(snapshot.read_text()).get("meetings",[]):
                    vid=uid("villa",clean_url(m["url"]));pid=uid("baseline",vid,m["day"])
                    if m.get("channel") and db.execute("SELECT 1 FROM proposals WHERE id=?",(pid,)).fetchone() and not db.execute("SELECT 1 FROM visit_contacts WHERE proposal=?",(pid,)).fetchone():
                        visit_contact(db,pid,vid,m["channel"],m.get("thread",""),m.get("agent",""),m.get("phone",""))

    @contextlib.contextmanager
    def db(self,mode):
        if mode not in ("work","demo"):raise ValueError("Неизвестная база")
        with LOCK:
            db=connect(self.root/(mode+".sqlite"))
            try:
                with db:yield db
            finally:db.close()

    def google(self,cfg=None):
        return Google(self.root,cfg or read_config(self.root)) if (self.root/"google-token.json").exists() else None

    def state(self,mode,shortlist=False):
        with self.db(mode) as db:
            inbox.expire(db)
            def rows(sql):return [dict(x) for x in db.execute(sql)]
            cfg=read_config(self.root)
            villas=rows("""SELECT v.*, EXISTS(SELECT 1 FROM favorites f WHERE f.villa=v.id) AS favorite,
                EXISTS(SELECT 1 FROM manual_viewing_agreements a WHERE a.villa=v.id) AS manual_viewing,
                (SELECT extras_idr FROM monthly_fees f WHERE f.villa=v.id) AS monthly_extras_idr
                ,a.start AS agreed_start FROM villas v LEFT JOIN agreed_viewing_times a ON a.villa=v.id
                ORDER BY sheetrow IS NULL DESC,sheetrow,id""")
            maps={r["villa"]:dict(url=f"/listing-maps/{mode}/{r['villa']}",source=r["source"])
                  for r in db.execute("SELECT villa,source FROM listing_maps")}
            photos=photo_index(db,mode)
            from photo_matches import duplicate_cards, matching_descriptions
            duplicates,possible=duplicate_cards(db)
            descriptions=matching_descriptions(villas)
            opened={row[0] for row in db.execute("SELECT villa FROM opened_listings")}
            current_urls=set(json.loads(setting(db,"progress_items","{}")))
            hit_links={}
            new_hit=set()
            for row in db.execute("SELECT villa,listing,original,first_run,created_card FROM hithouse_posts ORDER BY posted DESC"):
                hit_links.setdefault(row["villa"],[]).append(dict(listing=row["listing"],original=row["original"]))
                if row["created_card"] and row["first_run"]==setting(db,"progress_run"):new_hit.add(row["villa"])
            questions=inbox.viewing_questions(db)
            viewable=inbox.viewable_offers(db)
            aliases={}
            for url,vid in db.execute("SELECT url,villa FROM listing_aliases"):
                aliases.setdefault(vid,[]).append(url)
            for v in villas:
                v["photos"]=photos.get(v["id"],[])
                v["original_aliases"]=aliases.get(v["id"],[])
                v["duplicate_of"]=duplicates.get(v["id"])
                v["photo_matches"]=possible.get(v["id"],{})
                v["description_matches"]=descriptions.get(v["id"],[])
                v["opened"]=v["id"] in opened
                v["facebook_map"]=maps.get(v["id"])
                v["current_search"]=v["url"] in current_urls or v["id"] in new_hit
                v["hithouse"]=hit_links.get(v["id"],[])
                v["viewing_question"]=questions.get(v["id"],"")
                v["viewable"]=v["id"] in viewable
                v["offer_deferred"]=bool(viewable.get(v["id"],{}).get("deferred"))
            cards=rows("SELECT c.*,EXISTS(SELECT 1 FROM deferred_conversations d WHERE d.villa=c.villa) AS deferred FROM search_cards c")
            inquiries=inbox.inquiry_statuses(db)
            if shortlist:
                fields=("id","title","area","beds","price","available","next_step","visit","manual_viewing","agreed_start","closed","favorite","opened",
                        "url","pin","current_search","facebook_map","monthly_extras_idr","source","offer_review",
                        "viewing_question","viewable","offer_deferred","duplicate_of","photo_matches","description_matches","original_aliases")
                listed={c["villa"] for c in cards}
                brief=[]
                for v in villas:
                    item={key:v[key] for key in fields if v[key] not in (None,"",[],{})}
                    item["photos"]=[{k:p[k] for k in ("url","kind") if k in p} for p in v["photos"]] if v["id"] in listed else []
                    item["hithouse"]=[{"original":h["original"]} for h in v["hithouse"] if h["original"]]
                    brief.append(item)
                return dict(compact=True,mode=mode,now=now(),villas=brief,search_cards=cards,inquiries=inquiries,
                    search_progress=search_progress.snapshot(db,mode),refresh=refresh.summary(db),
                    update_schedule=update_schedule.read(db),run_id=setting(db,"run_id"),paused=setting(db,"paused")=="1",
                    contact_transport=setting(db,"contact_transport"),search_criteria=search_profile.criteria(db),
                    send_pending=bool(db.execute("SELECT 1 FROM drafts WHERE state IN ('armed','queued','login_wait','inflight') LIMIT 1").fetchone()))
            previews=inbox.offer_previews(db)
            for v in villas:
                if v["id"] in previews:
                    v["offer_preview"]=previews[v["id"]]
                    v["offer_message"]=previews[v["id"]]["body"]  # Also refresh previously opened clients.
            return dict(mode=mode,now=now(),search_tasks=search_tasks(),search_criteria=search_profile.criteria(db),
                search_options=dict(areas=search_profile.AREAS,housing=search_profile.HOUSING,bedrooms=search_profile.BEDROOMS),
                paused=setting(db,"paused")=="1",delivery=mode=="work" and enabled(db),deadline=setting(db,"deadline","2026-12-15"),
                contact_transport=setting(db,"contact_transport"),search_progress=search_progress.snapshot(db,mode),run_id=setting(db,"run_id"),search_cards=cards,inquiries=inquiries,run_count=len(json.loads(setting(db,"run_urls","[]"))),
                villas=villas,refresh=refresh.summary(db),update_schedule=update_schedule.read(db),offer_watch=setting(db,"offer_watch")=="1",
                rejections=rows("SELECT * FROM rejections ORDER BY stamp DESC,rowid DESC"),
                source_reader_ready=bool(db.execute("SELECT 1 FROM settings WHERE k='source_reader_seen' AND julianday(v)>=julianday('now','-5 minutes')").fetchone()),
                proposals=rows("""SELECT p.*,v.title,v.price,v.url,c.channel,c.thread,w.end AS arrival_end,
                    coalesce(nullif(c.name,''),v.agent) AS agent,coalesce(nullif(c.phone,''),v.phone) AS phone
                    FROM proposals p JOIN villas v ON v.id=p.villa LEFT JOIN visit_contacts c ON c.proposal=p.id
                    LEFT JOIN visit_arrival_windows w ON w.proposal=p.id ORDER BY start"""),
                drafts=rows("SELECT d.*,r.error,coalesce(v.title,d.thread) AS title FROM drafts d LEFT JOIN villas v ON v.id=d.villa LEFT JOIN manual_replies r ON r.id=d.id ORDER BY stamp DESC,d.rowid DESC LIMIT 300"),
                messages=inbox.displayed_messages(db,rows("SELECT m.*,v.title FROM messages m LEFT JOIN villas v ON v.id=m.villa ORDER BY stamp DESC LIMIT 500")),
                windows=rows("SELECT * FROM windows ORDER BY start"),sources=rows("""SELECT s.*,cc.scanned,cc.added,g.observed AS group_observed,g.checked AS group_checked,g.added AS group_added,a.stamp AS group_attempt,a.reason AS group_issue,a.scanned AS attempt_scanned,a.observed AS attempt_observed,a.added AS attempt_added,
                    (SELECT count(*) FROM source_villas sv WHERE sv.source_url=s.url) AS found FROM sources s LEFT JOIN group_feed_attempts a ON a.source_url=s.url LEFT JOIN channel_checks cc ON cc.source_url=s.url
                    LEFT JOIN (SELECT source_url,count(*) AS observed,sum(done) AS checked,sum(added) AS added FROM group_feed_posts
                               WHERE run=(SELECT v FROM settings WHERE k='run_id') GROUP BY source_url) g ON g.source_url=s.url ORDER BY s.rowid DESC"""),
                source_links=rows("SELECT * FROM source_villas"),source_intake=source_intake.history(db),
                source_screening=source_intake.screening_history(db),
                activity=rows("SELECT * FROM activity ORDER BY n DESC LIMIT 80"),health=rows("SELECT * FROM settings WHERE k LIKE 'health:%' OR k='sheet_read'"),
                config=dict(sheet=cfg.get("sheet_id",""),google=bool(self.google(cfg)),client=(self.root/"google-client.json").exists(),calendar=cfg.get("calendar_id",""),telegram=bool(cfg.get("telegram_token") and cfg.get("telegram_chat")),routes=bool(cfg.get("routes_key")),native=bool(cfg.get("native_whatsapp")),rotate=setting(db,"wa_rotate")=="1",sync=bool(cfg.get("sheet_sync")),chat=cfg.get("telegram_chat",""),journal=cfg.get("journal_sheet_id",""),busy=cfg.get("busy_calendars",["primary"])),
                paths=dict(root=str(self.root),extension=str(BASE/"browser"),native=str(BASE/"mac")))

    def action(self,mode,action,data):
        if action=="group-import":
            if mode!="work":raise ValueError("Нужна рабочая база")
            from group_feeds import stage
            return stage(self,data["run"],data)
        if action=="market-import":
            if mode!="work":raise ValueError("Нужна рабочая база")
            from direct_search import execute
            return execute(self,data["run"],"save",item=data)
        if action=="hit-import":
            if mode!="work":raise ValueError("Нужна рабочая база")
            from direct_search import execute
            result=execute(self,data["run"],action,item=data)
            from hit_gallery import cache_after_import
            cache_after_import(self,data["run"])
            return result
        if action in ("suggest-reply","compose-reply"):
            import reply_suggestions
            with self.db(mode) as db:
                vid=data["villa"]
                detail=inbox.detail(db,vid,mode=="demo")
                if action=="compose-reply":
                    notes=data.get("notes")
                    if not isinstance(notes,str) or not 0<len(notes.strip())<=4000:
                        raise ValueError("Напиши свои мысли, до 4000 символов.")
                    if not any(r["channel"]==data["channel"] and r["thread"]==data["thread"] for r in detail["routes"]):
                        raise ValueError("Выбери переписку этой виллы.")
                    turns=reply_suggestions.confirmed_turns(detail,vid,data["channel"],data["thread"])
                else:
                    turns=reply_suggestions.conversation(detail["messages"],detail["replies"],vid,data["channel"],data["thread"])
                    if not turns:return {}
                row=db.execute("SELECT url,source,title,area,price,pin,author_description,note FROM villas WHERE id=?",(vid,)).fetchone()
                profile=search_profile.criteria(db)
                russian=data["channel"]=="telegram" and bool(search_profile.russian_telegram_post(row))
            if action=="compose-reply":
                context=json.dumps(dict(reply_language="Russian" if russian else "English",listing=row["title"],conversation=[
                    dict(speaker="renter" if m["direction"]=="out" else "agent",text=m["body"][:2400])
                    for m in turns[-32:]],renter_notes=notes.strip()),ensure_ascii=False)
                return dict(body=reply_suggestions.write_from_notes(context))
            latest=turns[-1]
            answer=reply_suggestions.local_reply(turns,profile["move_in_by"],bool(row["pin"]),russian=russian)
            model=read_config(self.root).get("local_model")
            if model:
                context=json.dumps(dict(reply_language="Russian" if russian else "conversation language",listing=dict(row),search=profile,conversation=[
                    dict(speaker=m["direction"],text=m["body"]) for m in turns]),ensure_ascii=False)
                try:
                    generated=reply_suggestions.model_reply(model,context)
                    if generated and (not russian or re.search(r"[А-Яа-яЁё]",generated)):answer=generated
                except (OSError,ValueError,KeyError,RuntimeError,RemoteError):pass
            return dict(id=latest["id"],revision=latest["revision"],body=answer)
        if action=="resolve-pin":return expand_pin(data.get("url"))
        if action=="refresh-chats":return refresh.begin(self,mode,user_requested=True,scheduled=data.get("scheduled") is True)
        archive_checked=refresh.sync_open_conversation(self,data["villa"]) if mode=="work" and action=="villa-detail" else ""
        with self.db(mode) as db:
            if action=="update-schedule":
                db.execute("BEGIN IMMEDIATE")
                update_schedule.configure(db,data.get("kind"),data.get("minutes"))
                if data["kind"]=="chats":put(db,"offer_watch","0")
                return update_schedule.read(db)
            if action=="open-wa-draft" and setting(db,"contact_transport")=="browser":raise ValueError("Отправка подключена во встроенном браузере")
            if action=="search-criteria":
                db.execute("BEGIN IMMEDIATE")
                return search_profile.save_criteria(db,data,datetime.now(BALI).date())
            if action=="favorite":
                selected=data.get("selected")
                if type(selected) is not bool:raise ValueError("Укажите состояние отметки")
                vid=data["villa"]
                if not db.execute("SELECT 1 FROM villas WHERE id=?",(vid,)).fetchone():raise ValueError("Вилла не найдена")
                if selected:db.execute("INSERT OR IGNORE INTO favorites(villa) VALUES(?)",(vid,))
                else:db.execute("DELETE FROM favorites WHERE villa=?",(vid,))
                return {"favorite":selected}
            if action=="listing-map":
                db.execute("BEGIN IMMEDIATE")
                if data.get("run") and (data["run"]!=setting(db,"run_id") or setting(db,"paused")=="1" or search_progress.terminal(db)):
                    raise ValueError("Прогон завершён или остановлен")
                return {"villa":save_capture(db,data["original"],data["map_image"])}
            if action=="video-cover":
                db.execute("BEGIN IMMEDIATE")
                url=clean_url(data["original"])
                row=db.execute("SELECT id FROM villas WHERE url=? AND url!=''",(url,)).fetchone()
                if not row:raise ValueError("Оригинал не привязан к карточке")
                if db.execute("SELECT 1 FROM villa_photos WHERE villa=?",row).fetchone():return {"added":False}
                save_photos(db,row[0],[video_cover(data["video_frame"],url)])
                return {"added":True}
            if action in ("start-run", "stop-run", "pause"):
                db.execute("BEGIN IMMEDIATE")
                running = action=="start-run" or (action=="pause" and setting(db,"paused")=="1")
                if running and not update_schedule.claim(db,"search",data.get("scheduled") is True):return {}
                if running and data.get("scheduled") is True and db.execute("""SELECT 1 FROM drafts
                        JOIN manual_replies USING(id) WHERE state IN ('armed','queued','inflight','login_wait')
                        AND expires>? LIMIT 1""",(now(),)).fetchone():
                    return {}
                current=setting(db,"progress_run")
                if running and "previous" in data and data["previous"]!=current:
                    return {"running":setting(db,"paused")=="0"}
                set_running(db, running)
                chat=setting(db,"search_chat")
                run=setting(db,"run_id")
                if running and mode=="work" and run!=current and chat:
                    put(db,"search_dispatch","sending")
                    put(db,"dispatch_at",now())
                    threading.Thread(target=search_dispatch.dispatch,args=(self,run,chat),daemon=True).start()
                if not running and mode=="work":
                    for kind in update_schedule.KINDS:update_schedule.configure(db,kind,0)
                    put(db,"offer_watch","0")
                    sender.stop_pending()
                return {"running":running}
            if action=="search-review":
                vid=data["villa"];choice=data["choice"]
                db.execute("BEGIN IMMEDIATE")
                card=db.execute("SELECT * FROM search_cards WHERE villa=?",(vid,)).fetchone()
                if not card:raise ValueError("Объявление отсутствует в новом поиске")
                if card["review"]=="contacted" and choice in ("thinking","new"):
                    if choice=="thinking":
                        db.execute("INSERT OR IGNORE INTO deferred_conversations VALUES(?)",(vid,))
                    else:db.execute("DELETE FROM deferred_conversations WHERE villa=?",(vid,))
                    return {"review":"thinking" if choice=="thinking" else "contacted"}
                candidate=card["review"] in ("new","yearly","thinking","verify","excluded")
                return_to_excluded=card["review"]=="excluded" or card["return_to_excluded"]
                if choice=="restore" or (choice=="thinking" and card["review"]=="rejected"):
                    if db.execute("SELECT 1 FROM villas WHERE id=? AND available='unavailable' AND next_step=?",(vid,RENTED_STATUS)).fetchone():
                        raise ValueError("Вилла отмечена как сданная. Измени доступность в карточке, чтобы вернуть её в подбор.")
                    target="excluded" if return_to_excluded else "yearly" if card["lease_term"] else "verify" if card["reason"] else "new"
                    if choice=="thinking":target="thinking"
                    if card["review"]==target:return {"review":target}
                    if card["review"]!="rejected":raise ValueError("Обновите карточку: её статус уже изменился")
                    db.execute("UPDATE search_cards SET review=?,return_to_excluded=? WHERE villa=?",
                        (target,int(return_to_excluded and target!="excluded"),vid))
                    db.execute("""UPDATE villas SET closed=0,next_step='',dirty=1,
                        available=CASE WHEN available='unsuitable' THEN 'unknown' ELSE available END WHERE id=? AND closed=1
                        AND available!='unavailable' AND next_step IN ('Вручную · Не подошла','Мы отказались от виллы')""",(vid,))
                    return {"review":target}
                if choice=="new" and card["review"]=="thinking":
                    target="excluded" if return_to_excluded else "yearly" if card["lease_term"] else "verify" if card["reason"] else "new"
                    db.execute("UPDATE search_cards SET review=?,return_to_excluded=0 WHERE villa=?",(target,vid))
                    return {"review":target}
                if choice=="rejected" and card["review"]=="contacted":
                    inbox.set_status(db,vid,"unsuitable")
                    return {}
                if choice in ("thinking","rejected") and candidate:
                    db.execute("UPDATE search_cards SET review=?,return_to_excluded=? WHERE villa=?",
                        (choice,int(return_to_excluded),vid))
                    return {}
                if choice!="contact" or not (candidate or card["review"]=="contacted"):
                    raise ValueError("Проверьте состояние карточки")
                if setting(db,"paused")=="1":raise ValueError("Сначала начните прогон")
                if "run" in data and data["run"]!=setting(db,"run_id"):raise ValueError("Этот прогон завершён")
                if card["review"]=="contacted":
                    if data.get("retry") and mode=="work":
                        return outreach.retry(self,db,vid,data["retry"])
                    return {}
                v=db.execute("SELECT * FROM villas WHERE id=?",(vid,)).fetchone()
                if v["closed"]:raise ValueError("Измени статус виллы перед отправкой запроса")
                db.execute("DELETE FROM deferred_conversations WHERE villa=?",(vid,))
                routes=inbox.contacts(db,vid,mode=="demo")
                post=search_profile.russian_telegram_post(v)
                if post and mode=="work" and not setting(db,"search_chat"):raise ValueError("Для связи с автором нужен подключённый Telegram Web")
                if not routes and not post:raise ValueError("Найдите контакт в оригинале объявления")
                route=dict(channel="telegram",thread=post) if post else min(routes,key=lambda r:0 if r["channel"]=="whatsapp" else 1 if inbox.THREAD_URL.fullmatch(r["thread"]) else 2 if r["channel"]=="telegram" else 3)
                deadline=date.fromisoformat(search_profile.criteria(db)["move_in_by"])
                body=search_profile.first_message(v,card["shared"],card["monthly_idr"],card["lease_term"],deadline)
                key=inbox.queue_reply(db,vid,route["channel"],route["thread"],body,
                    uid("availability",vid,setting(db,"run_id")),mode=="demo",resolve_author=bool(post))
                db.execute("UPDATE search_cards SET review='contacted',return_to_excluded=? WHERE villa=?",
                    (int(return_to_excluded),vid))
                if mode=="work" and setting(db,"search_chat"):
                    return outreach.enqueue(self,db,key)
                if route["channel"]=="whatsapp" and mode=="work":
                    threading.Thread(target=sender.dispatch,args=(self,key),daemon=True).start()
                return {"id":key}
            if action=="request-viewing":
                vid=data["villa"]
                if setting(db,"paused")=="1":raise ValueError("Пайплайн на паузе")
                villa=db.execute("SELECT * FROM villas WHERE id=?",(vid,)).fetchone()
                if not villa or villa["closed"] or villa["available"]!="available":raise ValueError("Сначала подтвердите доступность виллы")
                reply=db.execute("SELECT channel,thread FROM messages WHERE villa=? AND direction='in' ORDER BY stamp DESC,rowid DESC LIMIT 1",(vid,)).fetchone()
                if not reply:raise ValueError("Откройте переписку и привяжите ответ агента")
                phrase="Thanks! When could we come and see the property? Please send a time that works for you and the meeting point."
                if reply["channel"]=="telegram" and search_profile.russian_telegram_post(villa):
                    phrase="Спасибо! Когда можно приехать на просмотр? Подскажите, пожалуйста, удобное время и место встречи."
                key=inbox.queue_reply(db,vid,reply["channel"],reply["thread"],phrase,uid("viewing-request",vid),mode=="demo")
                if mode=="work" and setting(db,"contact_transport")=="browser":return outreach.enqueue(self,db,key,inquiry=False)
                if mode=="work" and reply["channel"]=="whatsapp":
                    threading.Thread(target=sender.dispatch,args=(self,key),daemon=True).start()
                return {"id":key}
            if action=="villa-status":
                inbox.set_status(db,data["villa"],data["status"]);return inbox.villa_status(db,data["villa"])
            if action=="dismiss-reply":
                inbox.dismiss_reply(db,data["villa"],data["message"],data["revision"]);return {}
            if action=="villa-detail":
                inbox.expire(db)
                result=inbox.detail(db,data["villa"],mode=="demo")
                if data.get("listing") is True:
                    vid=data["villa"]
                    result["listing"]=dict(db.execute("SELECT author_description,note,personal_note FROM villas WHERE id=?",(vid,)).fetchone())
                    result["listing"]["hithouse"]=[dict(r) for r in db.execute("SELECT listing,original FROM hithouse_posts WHERE villa=? ORDER BY posted DESC",(vid,))]
                    result["listing"]["photo_sources"]=[r[0] for r in db.execute("SELECT source FROM villa_photos WHERE villa=? ORDER BY slot",(vid,))]
                    result["listing"]["rejections"]=[dict(r) for r in db.execute("SELECT kind,comment FROM rejections WHERE villa=? ORDER BY stamp DESC,rowid DESC",(vid,))]
                    result["listing"]["sources"]=[dict(r) for r in db.execute("SELECT s.url,s.description FROM sources s JOIN source_villas sv ON sv.source_url=s.url WHERE sv.villa=?",(vid,))]
                result["archive_checked"]=archive_checked
                result["web_checked"]=db.execute("""SELECT max(c.stamp) FROM threads t JOIN browser_inbox_checked c
                    USING(channel,thread) WHERE t.channel='whatsapp' AND t.villa=?""",(data["villa"],)).fetchone()[0]
                if data.get("opened") is True:
                    db.execute("INSERT OR IGNORE INTO opened_listings SELECT id FROM villas WHERE id=?",(data["villa"],))
                return result
            if action=="villa-note":return inbox.save_personal_note(db,data["villa"],data["text"],data["previous"])
            if action=="review-offer":return inbox.review_offer(db,data["villa"],data["choice"])
            if action=="sources":return {"url":save_source(db,data)}
            if action=="reject":
                inbox.reject(db,data["kind"],data["subject"],data.get("comment",""),data["expected"]);return {}
            if action=="watch-offers":
                update_schedule.configure(db,"chats",2 if data.get("enabled") is True else 0)
                put(db,"offer_watch","1" if data.get("enabled") is True else "0");return {}
            if action=="open-wa-draft" and mode=="work":return sender.open_draft(db,data["villa"],data["thread"],data["body"])
            if action=="refresh-status":return refresh.summary(db,data.get("id"))
            if action=="market-history":return market.save(db,data["items"],data["stamp"])
            if action=="send-notes":
                db.execute("BEGIN IMMEDIATE")
                vid,channel,thread,notes,nonce=(data.get(k) for k in ("villa","channel","thread","notes","nonce"))
                if not isinstance(notes,str) or not 0<len(notes.strip())<=4000 or not re.fullmatch(r"[\w-]{12,80}",nonce or ""):
                    raise ValueError("Введите мысли для ответа, до 4000 символов.")
                key=uid("manual-reply",vid,nonce)
                old=db.execute("SELECT * FROM note_replies WHERE id=?",(key,)).fetchone()
                if old:
                    if (old["channel"],old["thread"],old["notes"])!=(channel,thread,notes.strip()):raise ValueError("Изменился текст или получатель")
                    return {"id":key,"state":old["state"]}
                if setting(db,"paused")=="1":raise ValueError("Пайплайн на паузе")
                if {"channel":channel,"thread":thread} not in inbox.contacts(db,vid,mode=="demo"):
                    raise ValueError("Выбери переписку этой виллы.")
                db.execute("""INSERT INTO note_replies(id,villa,channel,thread,notes,nonce,run,stamp,state)
                    VALUES(?,?,?,?,?,?,?,?,'composing')""",(key,vid,channel,thread,notes.strip(),nonce,setting(db,"run_id"),now()))
                return {"id":key,"state":"composing"}
            if action=="manual-reply":
                if "cancel" in data:
                    if mode!="work":raise ValueError("Нужна рабочая переписка")
                    return outreach.cancel_reply(db,data["villa"],data["cancel"])
                if setting(db,"paused")=="1":raise ValueError("Пайплайн на паузе")
                if "retry" in data:
                    if mode!="work" or setting(db,"contact_transport")!="browser":raise ValueError("Нужна браузерная отправка")
                    db.execute("BEGIN IMMEDIATE")
                    return outreach.retry(self,db,data["villa"],data["retry"],manual_reply=True)
                key=inbox.queue_reply(db,data["villa"],data["channel"],data["thread"],data["body"],data["nonce"],mode=="demo")
                return self.deliver_reply(db,mode,key,data["channel"])
            if action=="reset-demo":
                if mode!="demo":raise ValueError("Сброс доступен только для учебной базы")
                for tbl in ("chat_refresh","market_chats","threads","messages","drafts","proposals","windows","travel","sources","captures","activity","settings","villas"):
                    db.execute("DELETE FROM "+tbl)
                seed(db);put(db,"initialized","1");return {}
            if mode=="demo" and action in ("settings","oauth","pair","capture-listing","capture-chat"):raise ValueError("Тестовая база изолирована от подключений")
            if action=="settings":
                cfg=read_config(self.root)
                for key in ("sheet_id","calendar_id","telegram_chat","telegram_token","routes_key","journal_sheet_id","transport"):
                    if data.get(key):cfg[key]=str(data[key]).strip()
                if "local_model" in data:cfg["local_model"]=data["local_model"].strip()
                if data.get("busy"):cfg["busy_calendars"]=[s.strip() for s in data["busy"].split(",") if s.strip()]
                if cfg.get("telegram_chat") and not re.fullmatch(r"[1-9]\d*",cfg["telegram_chat"]):raise ValueError("Нужен ID личного чата владельца")
                if cfg.get("telegram_token") and not re.fullmatch(r"\d+:[A-Za-z0-9_-]+",cfg["telegram_token"]):raise ValueError("Неверный формат токена Telegram")
                if "rotate" in data:put(db,"wa_rotate","1" if data["rotate"] else "0")
                if data.get("deadline"):date.fromisoformat(data["deadline"]);put(db,"deadline",data["deadline"])
                if cfg.get("journal_sheet_id") and cfg["journal_sheet_id"]==cfg["sheet_id"]:raise ValueError("Для журнала переписки укажите отдельную закрытую таблицу")
                if data.get("google_client"):
                    client=json.loads(data["google_client"])
                    if not client.get("installed",{}).get("client_id"):raise ValueError("Нужен JSON клиента Desktop от Google")
                    save_json(self.root/"google-client.json",{"installed":client["installed"]})
                for key in ("sheet_sync","native_whatsapp"):
                    if key in data:cfg[key]=bool(data[key])
                if cfg.get("sheet_sync") and not cfg.get("sheet_id"):raise ValueError("Укажите ID рабочей Google Таблицы")
                save_json(self.root/"config.json",cfg);return {}
            if action=="oauth":
                return {"url":Google(self.root,read_config(self.root)).begin(db,"http://127.0.0.1:"+str(PORT))}
            if action=="pair":return {"token":self.bridge}
            if action=="window":
                windows(db,data["start"],data["end"],data["origin"]);return {}
            if action=="travel":
                n=int(data["minutes"])
                if not 0<=n<=600 or not all(str(data.get(s,"")).strip() for s in ("origin","dest")):raise ValueError("Проверьте точки и длительность пути")
                db.execute("INSERT OR REPLACE INTO travel VALUES(?,?,?)",(data["origin"].strip(),data["dest"].strip(),n));return {}
            if setting(db,"paused")=="1":raise ValueError("Пайплайн на паузе")
            if action=="villa":
                return {"id":add_villa(db,data,True)}
            if action=="interest":
                first_draft(db,data["id"]);return {}
            if action=="bind":
                return {"thread":bind(db,data["channel"],data["thread"],data["villa"])}
            if action=="ingest":
                for m in sorted(data["messages"],key=lambda row:row["stamp"]):ingest(db,m)
                return {}
            if action=="attach":
                m=db.execute("SELECT * FROM messages WHERE id=?",(data["message"],)).fetchone()
                if not m or m["villa"]:raise ValueError("Реплика уже привязана или отсутствует")
                bind(db,m["channel"],m["thread"],data["villa"])
                db.execute("UPDATE messages SET villa=? WHERE id=?",(data["villa"],m["id"]))
                if m["direction"]!="unknown" and not db.execute("SELECT 1 FROM messages WHERE villa=? AND stamp>?",(data["villa"],m["stamp"])).fetchone():
                    negotiate(db,data["villa"],m["id"],m["body"],m["stamp"],m["direction"])
                return {}
            if action=="export-chat":
                v=db.execute("SELECT phone FROM villas WHERE id=?",(data["villa"],)).fetchone()
                if not v:raise ValueError("Выберите виллу")
                thread=data.get("thread") or v["phone"] or ""
                thread=bind(db,"whatsapp",thread,data["villa"])
                return {"count":whatsapp_export(db,data["text"],thread,data["owner"],data.get("day_first",True),data.get("offset","+08:00"))}
            if action=="propose":
                return {"id":proposal(db,data["villa"],data["start"],data["pin"],channel=data.get("channel",""),thread=data.get("thread","").strip())}
            if action=="screenshot-import":return save_review(db,data)
            if action=="photos":
                save_photos(db,data["villa"],data["photos"]);return {}
            if action=="decision":
                g=self.google() if mode=="work" else None
                if data["action"]=="approve":
                    result=inbox.confirm_viewing(db,data["id"],demo=mode=="demo",google=g)
                    if result:
                        if mode=="work" and result.get("id") and setting(db,"contact_transport")=="browser":
                            outreach.enqueue(self,db,result["id"],inquiry=False)
                        elif mode=="work" and result.get("channel")=="whatsapp":
                            threading.Thread(target=sender.dispatch,args=(self,result["id"]),daemon=True).start()
                        return result
                if mode=="work" and data["action"]=="approve" and not g:raise ValueError("Для рабочей записи подключите Google Календарь")
                state=decision(db,data["id"],data["action"],g)
                if mode=="demo" and state=="reserved":
                    row=db.execute("SELECT * FROM proposals WHERE id=?",(data["id"],)).fetchone()
                    draft(db,row["villa"],"Подтверждение","Thank you, see you at the villa at "+row["start"][11:16]+" Bali time.",row["id"])
                return {"state":state}
            raise ValueError("Неизвестная команда")

    def deliver_reply(self,db,mode,key,channel):
        if mode=="work" and setting(db,"contact_transport")=="browser":
            return outreach.enqueue(self,db,key,inquiry=False)
        if mode=="work" and channel=="whatsapp":
            threading.Thread(target=sender.dispatch,args=(self,key),daemon=True).start()
        return {"id":key}

    def prepare_next_reply(self,mode):
        with self.db(mode) as db:
            row=db.execute("SELECT * FROM note_replies WHERE state='composing' ORDER BY rowid LIMIT 1").fetchone()
            if not row:return False
            job=dict(row)
        try:
            answer=self.action(mode,"compose-reply",job)
            with self.db(mode) as db:
                db.execute("BEGIN IMMEDIATE")
                if not db.execute("SELECT 1 FROM note_replies WHERE id=? AND state='composing'",(job["id"],)).fetchone():return True
                if setting(db,"paused")=="1" or setting(db,"run_id")!=job["run"]:
                    db.execute("UPDATE note_replies SET state='superseded' WHERE id=?",(job["id"],))
                    return True
                key=inbox.queue_reply(db,job["villa"],job["channel"],job["thread"],answer["body"],job["nonce"],mode=="demo")
                db.execute("UPDATE note_replies SET state='queued' WHERE id=?",(key,))
                self.deliver_reply(db,mode,key,job["channel"])
        except Exception as exc:
            with self.db(mode) as db:
                db.execute("UPDATE note_replies SET state='failed',error=? WHERE id=? AND state='composing'",(str(exc)[:400],job["id"]))
        return True

    def bridge_call(self,path,data):
        with self.db("work") as db:
            if path in ("catalog","refresh-plan"):put(db,"extension_seen",now())
            active = setting(db,"paused")!="1"
            run_id = setting(db,"run_id")
            if path=="refresh-plan" and data.get("version")!=2:
                raise ValueError("Обновите расширение Виллы для управления прогоном")
            if path=="refresh-plan":
                put(db,"reader_heartbeat",now())
            if path=="run-status":
                return {"running":active,"run":run_id}
            if path=="send-permit":
                row=db.execute("SELECT state FROM drafts WHERE id=? AND channel=? AND thread=?",
                    (data.get("id"),data.get("channel"),data.get("thread"))).fetchone()
                return {"allowed":bool(active and run_id and data.get("run")==run_id and row and row["state"]=="inflight"
                                       and not restriction(db,data["channel"]))}
            if not active and path not in ("catalog","receipt"):
                if path=="refresh-plan":return {"stopped":True}
                if path=="manual-routes":return {"routes":[]}
                if path in ("manual-lease","source-plan","wa-web-plan"):return {}
                raise ValueError("Прогон остановлен")
            if "run" in data and data["run"]!=run_id and path!="receipt":
                raise ValueError("Этот прогон завершён")
            if path=="refresh-plan":return dict(refresh.plan(db),run=run_id,searchVersion=setting(db,"search_version"))
            if path in ("source-plan","reserve-listing","source","listing") and search_progress.terminal(db):
                if path=="source-plan":return {}
                if path=="reserve-listing":return {"open":False,"full":True}
                raise ValueError("Поиск этой партии завершён")
            if path=="source-plan" and setting(db,"search_chat"):return {}
            if path in ("source-plan","reserve-listing") and restriction(db,"facebook"):
                return {"open":False,"reason":restriction(db,"facebook")} if path=="reserve-listing" else {}
            if path=="wa-web-plan" and restriction(db,"whatsapp"):return {"phones":[]}
            if path=="reserve-listing":
                db.execute("BEGIN IMMEDIATE")
                if setting(db,"run_id")!=run_id or setting(db,"paused")=="1" or search_progress.terminal(db):
                    return {"open":False,"full":True}
                url=clean_url(data.get("url"))
                if not re.fullmatch(r"https://www\.facebook\.com/marketplace/item/\d+/",url):
                    raise ValueError("Нужна ссылка Marketplace")
                seen=json.loads(setting(db,"run_urls","[]"))
                if (db.execute("SELECT 1 FROM villas WHERE id=?",(uid("villa",url),)).fetchone() or
                    db.execute("SELECT 1 FROM listing_aliases WHERE url=?",(url,)).fetchone()):
                    return {"open":False,"full":len(seen)>=15}
                if url in seen or len(seen)>=15:return {"open":False,"full":len(seen)>=15}
                if not batch_items(db,[{"url":url}]):return {"open":False,"full":True}
                put(db,"progress_item",url)
                return {"open":True}
            if path=="source-plan":
                put(db,"source_reader_seen",now())
                if len(json.loads(setting(db,"run_urls","[]")))>=15:return {}
                finished=json.loads(setting(db,"progress_sources","{}"))
                selected=search_progress.marketplace_sources(db)
                src=next((s for s in due_sources(db) if s["url"] in selected and
                          (s["requested"] or s["url"] not in finished)),None)
                if src:
                    search_progress.set_source(db,src)
                    return {"url":src["url"],"browse_url":search_progress.browse_url(src["url"])}
                return {}
            if path=="source-result":
                src=db.execute("SELECT * FROM sources WHERE url=?",(data["url"],)).fetchone()
                if not src or not facebook_source(src["url"]):raise ValueError("Источник не зарегистрирован")
                if setting(db,"paused")=="1" and not src["requested"]:raise ValueError("Пауза")
                received=data.get("items",[])[:15]
                if search_progress.terminal(db):
                    known=json.loads(setting(db,"run_urls","[]"))
                    received=[i for i in received if clean_url(i.get("url")) in known]
                items=batch_items(db,[i for i in received if facebook_source(clean_url(i.get("url")))])
                store_results(db,src,items)
                for item in items:
                    url=clean_url(item.get("url"))
                    if search_profile.publication_allowed(item,datetime.now(BALI).date(),date.fromisoformat(search_profile.criteria(db,for_run=True)["published_from"])):
                        search_progress.saved(db,url,uid("villa",url))
                    else:search_progress.record(db,url,"excluded")
                failed=data.get("failed",[])
                if data.get("error") and setting(db,"progress_item"):
                    failed=[*failed,setting(db,"progress_item")]
                for url in failed[:15]:
                    search_progress.record(db,url,"failed")
                search_progress.finish_source(db,src,data.get("error"))
                db.execute("UPDATE sources SET last=?,error=?,requested=0 WHERE url=?",(now(),str(data.get("error") or "")[:250],src["url"]))
                return {}
            if path in ("wa-web-plan","wa-web-history"):
                job=db.execute("SELECT * FROM chat_refresh WHERE id=? AND julianday(started)>julianday('now','-5 minutes')",(data.get("id"),)).fetchone()
                if not job or not json.loads(job["whatsapp"] or "{}").get("webFallback"):return {}
                phones={r[0] for r in db.execute("SELECT DISTINCT thread FROM threads WHERE channel='whatsapp'") if inbox.PHONE.fullmatch(r[0])}
                if path=="wa-web-plan":return {"phones":sorted(phones)}
                checked=set();added=0
                for item in data.get("items",[]):
                    phone=item["phone"]
                    if phone not in phones or phone in checked or not item.get("messages"):continue
                    checked.add(phone)
                    for row in sorted(item["messages"],key=lambda m:m["stamp"]):
                        m=dict(row,channel="whatsapp",thread=phone)
                        if ingest(db,m,history=inbox.historical(db,m)):added+=1
                if checked:
                    refresh.finish(db,job["id"],"whatsapp",dict(state="done" if checked==phones else "partial",checked=len(checked),total=len(phones),added=added,
                        detail="WhatsApp Web. "+("Все рабочие номера проверены." if checked==phones else "Остальные рабочие диалоги не найдены в загруженном списке.")))
                return {"checked":len(checked),"added":added}
            if path=="market-history":return market.save(db,data["items"],data["stamp"])
            if path=="manual-routes":
                inbox.expire(db)
                return {"routes":[dict(r) for r in db.execute("SELECT DISTINCT d.thread,d.channel FROM drafts d JOIN manual_replies r USING(id) WHERE d.state='armed' AND r.expires>?",(now(),))]}
            if path=="manual-lease":return lease(db,data["channel"],data["thread"],True)
            if path=="refresh-done":
                refresh.finish(db,data["id"],"messenger",{k:data[k] for k in ("state","checked","total","added","detail") if k in data});return {}
            if path=="catalog":
                return {"villas":[dict(v) for v in db.execute("""SELECT id,title,phone,url,available,
                        (SELECT count(*) FROM villa_photos WHERE villa=villas.id AND bytes IS NOT NULL) AS cached_photos
                        FROM villas ORDER BY title""")]}
            if path=="photos":
                url=clean_url(data.get("url"))
                if not re.fullmatch(r"https://www\.facebook\.com/marketplace/item/\d+/?",url):
                    raise ValueError("Откройте отдельную карточку Marketplace")
                vid=uid("villa",url)
                if not db.execute("SELECT 1 FROM villas WHERE id=? AND available!='unavailable'",(vid,)).fetchone():raise ValueError("Вилла недоступна или отсутствует в таблице")
                save_photos(db,vid,data.get("photos"));return {}
            if path=="listing":
                if not clean_url(data["url"]).startswith("https://www.facebook.com/"):raise ValueError("Нужна карточка Facebook")
                if not batch_items(db,[data]):raise ValueError("Лимит прогона — 15 объявлений")
                if not search_profile.publication_allowed(data,datetime.now(BALI).date(),date.fromisoformat(search_profile.criteria(db,for_run=True)["published_from"])):
                    search_progress.record(db,clean_url(data["url"]),"excluded")
                    return {"saved":False}
                vid=add_villa(db,dict(data,source="Открытая карточка",picked=True),True)
                search_progress.saved(db,data["url"],vid)
                return {"id":vid}
            if path=="source":
                source=clean_url(data["url"])
                if not source.startswith("https://www.facebook.com/marketplace"):
                    raise ValueError("Для нового поиска нужен Facebook Marketplace")
                src=db.execute("SELECT * FROM sources WHERE url=?",(source,)).fetchone()
                if src:
                    store_results(db,src,batch_items(db,[i for i in data["items"][:15] if facebook_source(clean_url(i.get("url")))]))
                    db.execute("UPDATE sources SET last=?,error='' WHERE url=?",(now(),source))
                    return {}
                for item in batch_items(db,data["items"][:15]):
                    url=clean_url(item.get("url"))
                    if url.startswith("https://www.facebook.com/") and item.get("title") and search_profile.publication_allowed(item,datetime.now(BALI).date(),date.fromisoformat(search_profile.criteria(db,for_run=True)["published_from"])):
                        add_villa(db,dict(item,url=url,source=source),True)
                put(db,"health:Facebook источники",now()+" · проверена открытая страница")
                return {}
            if path=="bind":
                thread=bind(db,data["channel"],data["thread"],data["villa"])
                return {"thread":thread}
            if path=="messages":
                ch=data["channel"];thread=data["thread"]
                if not db.execute("SELECT 1 FROM threads WHERE channel=? AND thread=?",(ch,thread)).fetchone():raise ValueError("Чат не привязан")
                count=0
                for row in sorted(data["messages"],key=lambda m:m["stamp"]):
                    m=dict(row,channel=ch,thread=thread)
                    if ingest(db,m,history=inbox.historical(db,m)):count+=1
                put(db,"health:"+ch,now()+" · "+str(data.get("status","прочитано"))[:100])
                return {"count":count,"candidate":lease(db,ch,thread) if count==0 and data.get("canDeliver") else {}}
            if path=="receipt":
                return report(db,data["channel"],data["thread"],data["id"],data.get("verified") is True)
            raise ValueError("Неизвестный источник")

    def tick(self):
        with self.db("work") as db:
            schedule=update_schedule.read(db)
        clock=datetime.now(BALI)
        if update_schedule.due(schedule["search"],clock):
            self.action("work","start-run",{"scheduled":True})
        if update_schedule.due(schedule["chats"],clock):
            refresh.begin(self,"work",user_requested=True,scheduled=True)
        with self.db("work") as db:
            if setting(db,"paused")=="1":return
            search_progress.expire_start(db)
            browser_only=setting(db,"contact_transport")=="browser"
            collecting=not search_progress.terminal(db)
        cfg=read_config(self.root);g=self.google(cfg)
        def run(name,every,fn,allow_paused=False):
            with self.db("work") as db:
                if setting(db,"paused")=="1" and not allow_paused:return
                last=setting(db,"attempt:"+name)
                if last and datetime.now(BALI)<datetime.fromisoformat(last)+timedelta(seconds=every):return
                put(db,"attempt:"+name,now())
            try:
                with self.db("work") as db:
                    if setting(db,"paused")=="1":return
                    fn(db);put(db,"health:"+name,now()+" · успешно")
            except Exception as e:
                with self.db("work") as db:put(db,"health:"+name,now()+" · "+str(e)[:200])
        with self.db("work") as db:
            decline=db.execute("""SELECT d.id FROM drafts d JOIN manual_replies r USING(id) WHERE d.purpose='Отказ от замены'
                AND d.state='armed' AND (d.channel='whatsapp' OR ?) AND r.expires>? ORDER BY d.stamp LIMIT 1""",(browser_only,now())).fetchone()
            if decline and setting(db,"contact_transport")=="browser":
                try:outreach.enqueue(self,db,decline[0],inquiry=False)
                except ValueError as exc:
                    db.execute("UPDATE drafts SET state='failed' WHERE id=? AND state='armed'",(decline[0],))
                    db.execute("UPDATE manual_replies SET error=? WHERE id=?",(str(exc),decline[0]))
                decline=None
        if decline:sender.dispatch(self,decline[0])
        if collecting:scan_sources(self)
        if cfg.get("local_model"):
            from language import review
            run("Разбор ответов",60,lambda db:review(db,cfg["local_model"]))
        if g:
            if cfg.get("calendar_id"):run("Календарь",15,lambda db:reconcile_calendar(db,g))
            if cfg.get("sheet_sync"):run("Таблица",90,lambda db:None if setting(db,"fresh_search_from") else SheetSync(g,cfg["sheet_id"]).sync(db,cfg["sheet_name"]))
            if cfg.get("journal_sheet_id"):run("Журнал",120,lambda db:SheetSync(g,cfg["journal_sheet_id"]).journal(db))
        if cfg.get("telegram_token") and cfg.get("telegram_chat"):
            run("Telegram",5,lambda db:Telegram(cfg).poll(db,g),True)
        if cfg.get("native_whatsapp") and not browser_only:
            from native import collect
            run("WhatsApp Mac",60,collect)

def handler(app, mobile=None):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self,*args):pass
        def reply(self,code,body,content="application/json; charset=utf-8",cache="no-store",etag=None):
            raw=body if isinstance(body,bytes) else json.dumps(body,ensure_ascii=False).encode()
            self.send_response(code);self.send_header("Content-Type",content)
            if len(raw)>=1024 and content.startswith(("application/json","text/","image/svg+xml")):
                self.send_header("Vary","Accept-Encoding")
                encodings=self.headers.get("Accept-Encoding","")
                if "gzip" in (token.strip().lower() for token in encodings.split(",")):
                    raw=gzip.compress(raw,compresslevel=4)
                    self.send_header("Content-Encoding","gzip")
            self.send_header("Content-Length",str(len(raw)))
            self.send_header("Cache-Control",cache);self.send_header("X-Content-Type-Options","nosniff")
            if etag:self.send_header("ETag",etag)
            self.send_header("Referrer-Policy","no-referrer");self.send_header("X-Frame-Options","DENY")
            self.send_header("Content-Security-Policy","default-src 'self'; img-src 'self' https: blob:; style-src 'self'; script-src 'self'; connect-src 'self'; frame-ancestors 'none'; object-src 'none'")
            self.end_headers();self.wfile.write(raw)
        def guard(self):
            if mobile:
                if mobile.trusted(self.headers):return True
            elif self.headers.get("Host")==f"127.0.0.1:{PORT}":return True
            self.reply(403,{})
            return False

        def same_origin(self):
            return self.headers.get("Origin")==(mobile.origin if mobile else f"http://127.0.0.1:{PORT}")
        def do_GET(self):
            try:
                if not self.guard():return
                p=urlsplit(self.path);q=parse_qs(p.query)
                if mobile and p.path.startswith("/_scout/media/"):
                    if not hmac.compare_digest(self.headers.get("X-Scout-Media-Key",""),mobile.key):
                        return self.reply(404,{})
                    with contextlib.closing(inbox.readonly(app.root/"work.sqlite")) as db:
                        if p.path=="/_scout/media/catalog":return self.reply(200,preview_sync.catalog(db))
                        villa=re.fullmatch(r"/_scout/media/([a-f0-9]{24})",p.path)
                        slots=q.get("slot",[])
                        if villa and slots and all(str(i) in [str(n) for n in range(1,PHOTO_LIMIT+1)] for i in slots):
                            return self.reply(200,preview_sync.bundle(db,villa[1],set(map(int,slots))),"application/x-tar")
                    return self.reply(404,{})
                if mobile and not mobile.readable(p.path,q):return self.reply(404,{})
                if p.path=="/api/state":
                    compact=q.get("view")==["shortlist"]
                    state=app.state(q.get("mode",["work"])[0],shortlist=compact)
                    if mobile:
                        state.pop("paths",None)
                        state.pop("config",None)
                        state["remote"]=True
                    if compact:
                        version={k:v for k,v in state.items() if k not in ("now","search_progress","refresh")}
                        etag='"'+uid(version)+'"'
                        if self.headers.get("If-None-Match")==etag:return self.reply(304,b"",etag=etag)
                        return self.reply(200,state,etag=etag)
                    return self.reply(200,state)
                if p.path=="/api/run-progress":
                    mode=q.get("mode",["work"])[0]
                    with app.db(mode) as db:
                        db.execute("BEGIN")
                        progress=dict(search_progress.snapshot(db,mode),refresh=refresh.summary(db),ui_revision=ui_revision())
                    return self.reply(200,progress)
                if p.path=="/api/offers":
                    with app.db(q.get("mode",["work"])[0]) as db:
                        questions=inbox.viewing_questions(db)
                        offers=[dict(r,viewing_question=questions.get(r["id"],"")) for r in inbox.viewable_offers(db).values() if not r["deferred"]]
                    return self.reply(200,offers)
                capture=re.fullmatch(r"/listing-maps/(work|demo)/([0-9a-f]{24})",p.path)
                if capture:
                    with app.db(capture[1]) as db:
                        row=db.execute("SELECT bytes FROM listing_maps WHERE villa=?",(capture[2],)).fetchone()
                    return self.reply(200,row[0],image_type(row[0])) if row else self.reply(404,{})
                asset=re.fullmatch(r"/photos/(work|demo)/([0-9a-f]{24})/([1-9]\d*)",p.path)
                preview=preview_sync.PHOTO.fullmatch(p.path)
                if asset or preview:
                    mode,villa,slot=asset.groups() if asset else ("work",preview[1],preview[2])
                    if int(slot)>PHOTO_LIMIT:return self.reply(404,{})
                    with contextlib.closing(inbox.readonly(app.root/(mode+".sqlite"))) as db:
                        img=db.execute("SELECT bytes,mime,revision FROM villa_photos WHERE villa=? AND slot=?",(villa,slot)).fetchone()
                    if not img or not img[0] or (preview and img[2]!=preview[3]):return self.reply(404,{})
                    raw=img[0]
                    variant=preview[4] if preview else q.get("preview",[""])[0]
                    if variant in preview_sync.VARIANTS:
                        raw=photo_preview(raw,variant)
                    cache="private, max-age=2592000, immutable" if preview or q.get("v")==[img[2]] else "private, max-age=300"
                    return self.reply(200,raw,image_type(raw) or img[1],cache)
                if p.path=="/oauth":
                    with app.db("work") as db:Google(app.root,read_config(app.root)).finish(db,f"http://127.0.0.1:{PORT}",q.get("state",[""])[0],q.get("code",[""])[0])
                    self.send_response(303);self.send_header("Location","/");self.end_headers();return
                files={"/":("index.html","text/html"),"/app.js":("app.js","text/javascript"),"/inbox.js":("inbox.js","text/javascript"),"/screenshot.js":("screenshot.js","text/javascript"),"/style.css":("style.css","text/css")}
                if p.path in mobile_access.WEB_APP_FILES:
                    file=mobile_access.TOUCH_ICONS.get(p.path,p.path[1:])
                    cache="public, max-age=86400" if file!="app.webmanifest" else "no-cache"
                    return self.reply(200,(BASE/"web"/file).read_bytes(),mobile_access.WEB_APP_FILES[p.path],cache)
                if p.path=="/search-area.png":return self.reply(200,(BASE/"web"/"search-area.png").read_bytes(),"image/png")
                files.update({"/"+file:(file,mime) for file,mime in (
                    ("scout.css","text/css"),("scout-logo.svg","image/svg+xml"),("scout-icon.svg","image/svg+xml"),("scout-mark.svg","image/svg+xml"),("whatsapp.svg","image/svg+xml"),
                    ("progress.js","text/javascript"),("progress.css","text/css"),("map-import.html","text/html"),("video-cover.html","text/html"),("market-import.html","text/html"),("group-import.html","text/html"),("hit-import.html","text/html"),("hit-import.js","text/javascript"),("area.html","text/html"),("area.js","text/javascript"),("area-view.js","text/javascript"),("area.css","text/css"))})
                if p.path in files:
                    file,ct=files[p.path]
                    body=(BASE/"web"/file).read_bytes()
                    if file=="index.html":body=body.replace(b"__UI_REVISION__",ui_revision().encode())
                    return self.reply(200,body,ct+"; charset=utf-8")
                self.reply(404,{})
            except Exception as e:self.reply(400,{"error":str(e)})
        def do_POST(self):
            try:
                if not self.guard():return
                if mobile and self.path not in ("/api/action","/api/screenshot-preview"):return self.reply(404,{})
                n=int(self.headers.get("Content-Length",0))
                if n<0:return self.reply(400,{})
                if self.path=="/api/screenshot-preview":
                    if not self.same_origin():return self.reply(403,{})
                    if not 0<n<=16_000_000:return self.reply(413,{"error":"Выберите скриншот до 16 МБ"})
                    if self.headers.get_content_type() not in ("image/png","image/jpeg","image/webp"):return self.reply(415,{"error":"Нужен PNG, JPEG или WebP"})
                    return self.reply(200,recognize(self.rfile.read(n)))
                p=urlsplit(self.path)
                limit_mb=8 if p.path in ("/bridge/listing","/bridge/photos") else 4
                if n>limit_mb*1_000_000:raise ValueError(f"Максимальный размер запроса {limit_mb} МБ")
                if self.headers.get_content_type()!="application/json":return self.reply(415,{})
                if p.path.startswith("/bridge/"):
                    if not hmac.compare_digest(self.headers.get("X-Villa-Key",""),app.bridge):return self.reply(403,{})
                    data=json.loads(self.rfile.read(n))
                    return self.reply(200,app.bridge_call(p.path[8:],data))
                if not self.same_origin():return self.reply(403,{})
                if p.path!="/api/action":return self.reply(404,{})
                data=json.loads(self.rfile.read(n))
                if mobile and (data.get("mode")!="work" or data.get("action") not in mobile_access.ACTIONS):
                    return self.reply(403,{"error":"Это действие доступно на Mac"})
                self.reply(200,app.action(data["mode"],data["action"],data.get("data",{})))
            except Exception as e:self.reply(400,{"error":str(e)})
    return Handler

def main():
    global PORT
    parser=argparse.ArgumentParser();parser.add_argument("command",choices=["serve","doctor","demo"],default="serve",nargs="?")
    parser.add_argument("--root",type=Path,default=BASE/"var");parser.add_argument("--port",type=int,default=PORT)
    parser.add_argument("--continue-run",metavar="ID",help="Продолжить конкретный действующий прогон после обновления панели")
    parser.add_argument("--public-origin",help="HTTPS-адрес защищённой мобильной панели")
    parser.add_argument("--mobile-port",type=int,default=8767,help="Локальный порт для SSH-туннеля")
    args=parser.parse_args();PORT=args.port;os.umask(0o077)
    app=App(args.root)
    if args.command!="serve":
        s=app.state("demo" if args.command=="demo" else "work")
        print(json.dumps({"mode":s["mode"],"villas":len(s["villas"]),"visits":len(s["proposals"]),"drafts":len(s["drafts"]),"realtor_delivery":"disabled","google":s["config"]["google"],"telegram":s["config"]["telegram"]},ensure_ascii=False,indent=2));return
    mobile_server=None
    if args.public_origin:
        access=mobile_access.MobileAccess(args.public_origin,os.environ.get("VILLA_PROXY_KEY",""))
        mobile_server=ThreadingHTTPServer(("127.0.0.1",args.mobile_port),handler(app,access))
    server=ThreadingHTTPServer(("127.0.0.1",PORT),handler(app))
    with app.db("work") as db:
        db.execute("BEGIN IMMEDIATE")
        outreach.recover_outbox(db)
        continuing=bool(args.continue_run and args.continue_run==setting(db,"run_id") and setting(db,"paused")=="0")
        if continuing and not search_progress.terminal(db) and search_progress.snapshot(db,"work")["phase"] in ("complete","source_error"):
            search_progress.end(db,search_progress.snapshot(db,"work")["phase"])
        if continuing and not setting(db,"progress_run"):
            search_progress.begin(db,args.continue_run)
    if not continuing:
        with app.db("work") as db:set_running(db,False)
    stopped=threading.Event()
    def worker():
        from photo_matches import index_missing
        backfill=True
        while not stopped.is_set():
            if backfill:
                try:
                    with app.db("work") as db:backfill=index_missing(db,limit=8)==8
                except Exception as e:
                    print("Photo index:",type(e).__name__,file=sys.stderr)
            try:app.tick()
            except Exception as e:print("Coordinator:",type(e).__name__,file=sys.stderr)
            stopped.wait(4)
    def reply_worker():
        while not stopped.is_set():
            try:
                worked=app.prepare_next_reply("work")
                worked=app.prepare_next_reply("demo") or worked
            except Exception as exc:
                print("Reply preparation:",type(exc).__name__,file=sys.stderr)
                worked=False
            if not worked:stopped.wait(2)
    def dispatch_worker():
        while not stopped.is_set():
            app.outbox_ready.clear()
            try:outreach.wake_pending(app)
            except Exception as exc:
                print("Reply dispatch:",type(exc).__name__,file=sys.stderr)
            app.outbox_ready.wait(4)
    threading.Thread(target=dispatch_worker,daemon=True).start()
    threading.Thread(target=reply_worker,daemon=True).start()
    if mobile_server:
        threading.Thread(target=mobile_server.serve_forever,daemon=True).start()
    threading.Thread(target=worker,daemon=True).start()
    print(f"Панель: http://127.0.0.1:{PORT}/",flush=True)
    try:server.serve_forever()
    except KeyboardInterrupt:pass
    finally:
        stopped.set()
        server.server_close()
        if mobile_server:mobile_server.shutdown();mobile_server.server_close()

if __name__=="__main__":main()

