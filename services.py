"""Outbound HTTP services. Broker channels have no network writer."""
import json
import os
import re
import secrets
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta
from pathlib import Path

from run_control import set_running
from core import BALI, BUFFER, VISIT, change, clean_url, draft, log, now, put, setting, uid

SCOPE="https://www.googleapis.com/auth/calendar.events https://www.googleapis.com/auth/calendar.freebusy https://www.googleapis.com/auth/spreadsheets"

class RemoteError(Exception):
    def __init__(self,status,service):
        super().__init__(f"{service}: HTTP {status}")
        self.status=status

def http(url,method="GET",data=None,headers=None,form=False):
    hdr=dict(headers or {})
    content=None
    if data is not None:
        content=(urllib.parse.urlencode(data) if form else json.dumps(data)).encode()
        hdr["Content-Type"]="application/x-www-form-urlencoded" if form else "application/json"
    try:
        with urllib.request.urlopen(urllib.request.Request(url,data=content,headers=hdr,method=method),timeout=15) as res:
            data=res.read(12_000_000)
            return json.loads(data) if data else {}
    except urllib.error.HTTPError as exc:
        raise RemoteError(exc.code,urllib.parse.urlsplit(url).hostname) from None
    except (OSError,ValueError):
        raise RuntimeError("Соединение недоступно: "+str(urllib.parse.urlsplit(url).hostname)) from None

def read_config(root):
    cfg=root/"config.json"
    defaults=dict(sheet_id="",calendar_id="",busy_calendars=["primary"],telegram_chat="",transport="DRIVE",sheet_name="Sheet1")
    if cfg.exists():
        defaults.update(json.loads(cfg.read_text()))
    return defaults

def save_json(path,data):
    tmp=path.with_suffix(".new")
    with open(tmp,"w",encoding="utf-8",opener=lambda fn,mode:os.open(fn,mode,0o600)) as f:
        json.dump(data,f,ensure_ascii=False,indent=2)
    os.replace(tmp,path)

def route_point(loc):
    p=urllib.parse.urlsplit(loc)
    if p.scheme:
        query=urllib.parse.parse_qs(p.query)
        coord=(query.get("query") or query.get("q") or query.get("destination") or [""])[0]
        if not coord:
            m=re.search(r"!3d(-?\d+\.\d+)!4d(-?\d+\.\d+)",urllib.parse.unquote(loc))
            coord=(m[1]+","+m[2]) if m else ""
        if not coord:raise ValueError("Для короткой ссылки на карту введите длительность участка или координаты входа")
        loc=coord
    m=re.fullmatch(r"(-?\d+(?:\.\d+)?),\s*(-?\d+(?:\.\d+)?)",loc)
    if m:
        lat,lng=map(float,m.groups())
        if abs(lat)>90 or abs(lng)>180:raise ValueError("Неверные координаты")
        return {"location":{"latLng":{"latitude":lat,"longitude":lng}}}
    return {"address":loc}

class Google:
    def __init__(self,root,config):
        self.root=root;self.config=config;self.cache=None

    def credentials(self):
        path=self.root/"google-client.json"
        if not path.exists():raise ValueError("Для Google нужен файл Desktop OAuth client в настройках")
        return json.loads(path.read_text())["installed"]

    def begin(self,db,base):
        from hashlib import sha256
        from base64 import urlsafe_b64encode
        client=self.credentials(); state=secrets.token_urlsafe(32); verifier=secrets.token_urlsafe(48)
        put(db,"oauth_state",state);put(db,"oauth_verifier",verifier);put(db,"oauth_time",now())
        return "https://accounts.google.com/o/oauth2/v2/auth?"+urllib.parse.urlencode(dict(client_id=client["client_id"],redirect_uri=base+"/oauth",scope=SCOPE,response_type="code",state=state,access_type="offline",prompt="consent",code_challenge_method="S256",code_challenge=urlsafe_b64encode(sha256(verifier.encode()).digest()).decode().rstrip("=")))

    def finish(self,db,base,state,code):
        saved=setting(db,"oauth_state")
        if not saved or not secrets.compare_digest(state,saved) or datetime.fromisoformat(setting(db,"oauth_time"))<datetime.now(BALI)-timedelta(minutes=15):
            raise ValueError("Ссылка авторизации истекла")
        c=self.credentials()
        result=http("https://oauth2.googleapis.com/token","POST",dict(client_id=c["client_id"],client_secret=c.get("client_secret",""),redirect_uri=base+"/oauth",code=code,code_verifier=setting(db,"oauth_verifier"),grant_type="authorization_code"),form=True)
        if not result.get("refresh_token"): raise ValueError("Google не выдал refresh token")
        save_json(self.root/"google-token.json",{"refresh_token":result["refresh_token"]})
        put(db,"oauth_state","");put(db,"oauth_verifier","");self.cache=None

    def token(self):
        if self.cache and self.cache[1]>datetime.now(BALI):return self.cache[0]
        c=self.credentials()
        ref=json.loads((self.root/"google-token.json").read_text())["refresh_token"]
        result=http("https://oauth2.googleapis.com/token","POST",dict(client_id=c["client_id"],client_secret=c.get("client_secret",""),refresh_token=ref,grant_type="refresh_token"),form=True)
        self.cache=(result["access_token"],datetime.now(BALI)+timedelta(seconds=result.get("expires_in",3600)-60))
        return self.cache[0]

    def api(self,url,method="GET",data=None):
        return http(url,method,data,{"Authorization":"Bearer "+self.token()})

    def busy(self,start,end):
        ids=list(dict.fromkeys(self.config["busy_calendars"]+[self.config["calendar_id"]]))
        if not ids or not all(ids):raise ValueError("Выберите календарь для просмотров")
        reply=self.api("https://www.googleapis.com/calendar/v3/freeBusy","POST",dict(timeMin=start.isoformat(),timeMax=end.isoformat(),items=[dict(id=i) for i in ids]))
        busy=[]
        for i in ids:
            if i not in reply.get("calendars",{}) or reply["calendars"][i].get("errors"):
                raise ValueError("Не удалось проверить занятость всех календарей")
            for x in reply["calendars"][i]["busy"]:
                busy.append((datetime.fromisoformat(x["start"].replace("Z","+00:00")),datetime.fromisoformat(x["end"].replace("Z","+00:00"))))
        return busy

    def event_url(self):
        return "https://www.googleapis.com/calendar/v3/calendars/"+urllib.parse.quote(self.config["calendar_id"],safe="")+"/events"

    def verify_slot(self,eid,start,end):
        ids=list(dict.fromkeys(self.config["busy_calendars"]+[self.config["calendar_id"]]))
        for cid in ids:
            url="https://www.googleapis.com/calendar/v3/calendars/"+urllib.parse.quote(cid,safe="")+"/events?"
            params=dict(timeMin=start.isoformat(),timeMax=end.isoformat(),singleEvents="true",maxResults=2500,fields="items(id,status,transparency),nextPageToken")
            while True:
                result=self.api(url+urllib.parse.urlencode(params))
                if any(e["id"]!=eid and e.get("status")!="cancelled" and e.get("transparency")!="transparent" for e in result.get("items",[])):
                    return False
                if not result.get("nextPageToken"):break
                params["pageToken"]=result["nextPageToken"]
        return True

    def existing(self,eid,pid):
        try:r=self.api(self.event_url()+"/"+eid)
        except RemoteError as e:
            if e.status==404:return False
            raise
        if r.get("extendedProperties",{}).get("private",{}).get("villaProposal")!=pid or r.get("status")=="cancelled":
            raise ValueError("Событие изменено в календаре. Проверьте вручную.")
        return True

    def record(self,p,v):
        start=datetime.fromisoformat(p["start"])
        eid="b"+p["id"]
        body=dict(id=eid,location=p["pin"] or "",start={"dateTime":start.isoformat()},
                  end={"dateTime":(start+timedelta(minutes=VISIT)).isoformat()},
                  extendedProperties={"private":{"villaProposal":p["id"]}})
        if p["state"]=="confirmed":
            body.update(summary="Просмотр · "+v["title"][:80],visibility="private",
                        description="Время подтверждено в переписке.\n"+(v["url"] or ""))
        else:
            body.update(summary="Удержание · "+v["title"][:80],description="Личный резерв. Подтверждение риелтору отключено.\n"+(v["url"] or "")+"\n"+(v["phone"] or ""))
        try:self.api(self.event_url()+"?sendUpdates=none","POST",body)
        except RemoteError as e:
            if e.status!=409 or not self.existing(eid,p["id"]):raise
        return eid

    def travel(self,origin,dest,when):
        key=self.config.get("routes_key")
        if not key:raise ValueError("Для этого участка нет расчёта дороги. Введите длительность в панели.")
        body=dict(origin=route_point(origin),destination=route_point(dest),travelMode=self.config.get("transport","DRIVE"),routingPreference="TRAFFIC_AWARE",departureTime=max(when,datetime.now(BALI)+timedelta(seconds=30)).isoformat())
        r=http("https://routes.googleapis.com/directions/v2:computeRoutes","POST",body,{"X-Goog-Api-Key":key,"X-Goog-FieldMask":"routes.duration"})
        if not r.get("routes"):raise ValueError("Маршрут не найден")
        import math
        return math.ceil(float(r["routes"][0]["duration"].rstrip("s"))/60)

def windows(db,start,end,origin):
    a,b=(datetime.fromisoformat(s) for s in (start,end))
    if any(x.tzinfo is None for x in (a,b)) or b<=a or not origin.strip():raise ValueError("Нужны окно по Бали и точка выезда")
    db.execute("INSERT OR REPLACE INTO windows VALUES(?,?,?)",(a.astimezone(BALI).isoformat(timespec="minutes"),b.astimezone(BALI).isoformat(timespec="minutes"),origin.strip()))

def assess(db,p,google=None,clock=None):
    if isinstance(google,Google):google.config["transport"]=setting(db,"transport",google.config.get("transport","DRIVE"))
    a=datetime.fromisoformat(p["start"]);b=a+timedelta(minutes=VISIT)
    if a<=(clock or datetime.now(BALI)):raise ValueError("Время предложения уже прошло")
    window=db.execute("SELECT * FROM windows WHERE start<=? AND end>=? ORDER BY start DESC LIMIT 1",(a.isoformat(timespec="minutes"),b.isoformat(timespec="minutes"))).fetchone()
    if not window:raise ValueError("Время вне заданных окон")
    wa,wb=datetime.fromisoformat(window["start"]),datetime.fromisoformat(window["end"])
    others=db.execute("SELECT * FROM proposals WHERE id<>? AND state IN ('reserved','calendar_pending','recorded','confirmed') AND substr(start,1,10)=? ORDER BY start",(p["id"],a.date().isoformat())).fetchall()
    previous_end,origin=wa,window["origin"]; next_start,dest=wb,None
    for other in others:
        x=datetime.fromisoformat(other["start"]);y=x+timedelta(minutes=VISIT)
        if a<y and b>x:raise ValueError("Время уже занято просмотром")
        if y<=a and y>=previous_end:previous_end,origin=y,other["pin"]
        if x>=b and x<=next_start:next_start,dest=x,other["pin"]
    def minutes(x,y,depart):
        if x==y:return 0
        manual=db.execute("SELECT minutes FROM travel WHERE origin=? AND dest=?",(x,y)).fetchone()
        if manual:return manual[0]
        if google:return google.travel(x,y,depart)
        raise ValueError("Нужно время пути: "+x+" → "+y)
    before=minutes(origin,p["pin"],previous_end); after=minutes(p["pin"],dest,b) if dest else 0
    leave=a-timedelta(minutes=before+(BUFFER if before else 0))
    until=b+timedelta(minutes=after+(BUFFER if dest else 0))
    if leave<previous_end or until>next_start:raise ValueError("Не хватает времени на дорогу и просмотр")
    if google and any(s<until and e>leave for s,e in google.busy(leave,until)):raise ValueError("Google Календарь занят")
    return before,after

def decision(db,pid,action,google=None,clock=None):
    p=db.execute("SELECT * FROM proposals WHERE id=?",(pid,)).fetchone()
    if not p:raise ValueError("Предложение не найдено")
    if action not in ("approve","other","skip"):raise ValueError("Неизвестное решение")
    if p["state"]!="offered":return p["state"]
    if action!="skip" and db.execute("SELECT 1 FROM villas WHERE id=? AND offer_review IN ('pending','skipped')",(p["villa"],)).fetchone():
        raise ValueError("Сначала выбери виллу в разделе «Предложения»")
    if action=="approve":
        assess(db,p,google,clock)
        state="calendar_pending" if google else "reserved"
        change(db,p["villa"],"Резерв согласован. Подтверждение риелтору отключено",visit=state)
    else:
        state="declined" if action=="skip" else "reschedule"
        change(db,p["villa"],"Просмотр отклонён" if action=="skip" else "Запросить другой час",visit=state)
        if action=="other":draft(db,p["villa"],"Перенос","Could you offer another time for the viewing?",pid)
    db.execute("UPDATE proposals SET state=? WHERE id=?",(state,pid))
    log(db,"Календарь","Решение "+state)
    return state

def reconcile_calendar(db,g,clock=None):
    for p in db.execute("SELECT * FROM proposals WHERE state='calendar_pending'").fetchall():
        try:
            eid="b"+p["id"]
            if not g.existing(eid,p["id"]):
                assess(db,p,g,clock)
                v=db.execute("SELECT * FROM villas WHERE id=?",(p["villa"],)).fetchone()
                eid=g.record(p,v)
            start=datetime.fromisoformat(p["start"])
            if not g.verify_slot(eid,start,start+timedelta(minutes=VISIT)):
                g.api(g.event_url()+"/"+eid+"?sendUpdates=none","DELETE")
                raise ValueError("В календаре появилась другая встреча")
            db.execute("UPDATE proposals SET state='recorded',event=?,detail='' WHERE id=?",(eid,p["id"]))
            change(db,p["villa"],"Личный резерв в календаре. Подготовлен черновик",visit="recorded")
            draft(db,p["villa"],"Подтверждение","Thank you! I can come on "+p["start"][:16].replace("T"," ")+" Bali time. See you at the villa.",p["id"])
        except ValueError as exc:
            db.execute("UPDATE proposals SET state='conflict',detail=? WHERE id=?",(str(exc),p["id"]))
            change(db,p["villa"],str(exc),visit="conflict")
    for p in db.execute("SELECT * FROM proposals WHERE state IN ('revoked','declined') AND event<>''").fetchall():
        # Delete only an event created by this pipeline and still owned by this proposal.
        try:
            if g.existing(p["event"],p["id"]):g.api(g.event_url()+"/"+p["event"]+"?sendUpdates=none","DELETE")
        except RemoteError as exc:
            if exc.status not in (404,410):raise
        db.execute("UPDATE proposals SET event='' WHERE id=?",(p["id"],))
    for p in db.execute("""SELECT p.*,v.title,v.url FROM proposals p JOIN villas v ON v.id=p.villa
            WHERE p.state='confirmed' AND (p.event='' OR p.detail<>'Подтверждено риелтору')
            AND julianday(p.start)>julianday(?)""", ((clock or datetime.now(BALI)).isoformat(),)).fetchall():
        eid=p["event"] or "b"+p["id"]
        if g.existing(eid,p["id"]):
            g.api(g.event_url()+"/"+eid+"?sendUpdates=none","PATCH",{
                "summary":"Просмотр · "+p["title"][:80],"description":"Время подтверждено в переписке.\n"+(p["url"] or ""),
                "location":p["pin"] or "","visibility":"private"})
        elif p["event"]:
            continue
        else:
            eid=g.record(p,p)
        db.execute("UPDATE proposals SET event=?,detail='Подтверждено риелтору' WHERE id=?",(eid,p["id"]))

def coordinator_reply(db,command,clock=None):
    clock=clock or datetime.now(BALI)
    low=command.strip().lower()
    if low in ("/pause","пауза","поиск закончен"):
        set_running(db,False);return "Проверки остановлены"
    if low in ("/resume","продолжить"):
        set_running(db,True);return "Проверки возобновлены"
    if low.startswith("/window "):
        _,day,left,right,origin=command.split(maxsplit=4)
        windows(db,day+"T"+left+"+08:00",day+"T"+right+"+08:00",origin)
        return "Окно сохранено по времени Бали"
    day=(clock+timedelta(days=int("завтра" in low))).date().isoformat()
    slots=re.findall(r"(?:с\s+)?(\d{1,2})(?::(\d{2}))?\s*(?:до|[-–])\s*(\d{1,2})(?::(\d{2}))?",low)
    if slots and ("завтра" in low or "сегодня" in low):
        place=re.search(r"(?:выезжаю (?:из|от)|точка выезда|старт)\s+(.+?)(?:\s+на (?:байке|машине)|[.;\n]|$)",command,re.I)
        origin=place[1].strip(" .,") if place else setting(db,"origin")
        if not origin:return "Откуда выезжаешь? Добавь к окнам «выезжаю из …»."
        for h,m,k,n in slots:
            windows(db,f"{day}T{int(h):02}:{m or '00'}+08:00",f"{day}T{int(k):02}:{n or '00'}+08:00",origin)
        put(db,"origin",origin)
        if "на байке" in low:put(db,"transport","TWO_WHEELER")
        if "на машине" in low:put(db,"transport","DRIVE")
        return f"На {day} сохранено окон: {len(slots)}. Выезд из {origin}. Время Бали."
    if low in ("/tomorrow","маршрут","маршрут на завтра","что завтра смотрю"):
        day=(clock+timedelta(days=1)).date().isoformat()
        active=db.execute("""SELECT p.start,p.pin,v.title,p.detail,p.state FROM proposals p JOIN villas v ON v.id=p.villa
         WHERE substr(p.start,1,10)=? AND (p.state='confirmed' OR (p.state='reserved' AND p.detail='Ранее согласовано в переписке')) ORDER BY p.start""",(day,)).fetchall()
        return "\n\n".join([day+" · Бали"]+[r["start"][11:16]+" · "+r["title"]+"\n"+r["pin"] for r in active]) if active else "На завтра подтверждённых просмотров пока нет"
    count=db.execute("SELECT count(*) FROM proposals WHERE state='offered'").fetchone()[0]
    return f"На согласовании: {count}. Можно написать «завтра с 10 до 12, выезжаю из Переренана на байке». Команды /tomorrow, /pause, /resume."

class Telegram:
    def __init__(self,config):
        self.token=config.get("telegram_token","");self.owner=str(config.get("telegram_chat",""))
    def call(self,method,data):
        if not self.owner or not self.token:raise ValueError("Укажите Telegram chat ID владельца и токен")
        result=http("https://api.telegram.org/bot"+self.token+"/"+method,"POST",data)
        if not result.get("ok"):raise ValueError("Telegram не принял запрос")
        return result["result"]
    def tell(self,text,buttons=None):
        payload={"chat_id":self.owner,"text":text,"link_preview_options":{"is_disabled":True}}
        if buttons:payload["reply_markup"]={"inline_keyboard":[buttons]}
        return self.call("sendMessage",payload)
    def poll(self,db,g=None):
        for u in self.call("getUpdates",{"offset":int(setting(db,"tg_cursor","0")),"timeout":0,"allowed_updates":["message","callback_query"]}):
            cb=u.get("callback_query");m=(cb or {}).get("message") or u.get("message",{})
            if m.get("chat",{}).get("type")=="private" and str(m["chat"]["id"])==self.owner and str((cb or m).get("from",{}).get("id"))==self.owner:
                answer=""
                try:
                    if cb:
                        action,pid=cb.get("data","").split("|",1)
                        if setting(db,"paused")=="1":raise ValueError("Пайплайн на паузе")
                        if action=="approve" and not g:raise ValueError("Сначала подключите Google Календарь")
                        answer=decision(db,pid,action,g)
                    else:
                        answer=coordinator_reply(db,m.get("text","").strip())
                except (ValueError,RuntimeError,RemoteError) as exc:answer=str(exc)
                if cb:self.call("answerCallbackQuery",{"callback_query_id":cb["id"],"text":answer[:180]})
                else:self.tell(answer)
            put(db,"tg_cursor",u["update_id"]+1)
        if setting(db,"paused")=="1":return
        for p in db.execute("SELECT p.*,v.title FROM proposals p JOIN villas v ON v.id=p.villa WHERE state IN ('conflict','revoked','confirmed','recorded')").fetchall():
            marker="tg_status:"+p["id"]
            if setting(db,marker)==p["state"]:continue
            words={"conflict":"Нужно другое время","revoked":"Предложение отменено","confirmed":"Просмотр подтверждён","recorded":"Личный резерв в Google Календаре"}
            self.tell(words[p["state"]]+" · "+p["title"]+"\n"+p["start"][:16].replace("T"," ")+" по Бали\n"+p["detail"])
            put(db,marker,p["state"])
        for p in db.execute("SELECT p.*,v.title,v.price,v.url FROM proposals p JOIN villas v ON v.id=p.villa WHERE p.state='offered' AND p.notice='' AND v.offer_review NOT IN ('pending','skipped')").fetchall():
            if not g:continue
            try:before,_=assess(db,p,g)
            except ValueError as exc:
                db.execute("UPDATE proposals SET detail=? WHERE id=?",(str(exc),p["id"]));continue
            msg=f"{p['start'][:16].replace('T',' ')} · Бали\n{p['title']}\n{p['price']}\nДорога до виллы: {before} мин.\n{p['pin']}\n{p['url'] or ''}"
            buttons=[{"text":name,"callback_data":action+"|"+p["id"]} for action,name in (("approve","Подтвердить"),("other","Другое время"),("skip","Отклонить"))]
            out=self.tell(msg,buttons)
            db.execute("UPDATE proposals SET notice=?,detail='' WHERE id=?",(str(out["message_id"]),p["id"]))

