"""Import dated messages visible in a Marketplace conversation with a known listing."""
import re
from datetime import datetime,timedelta
from core import bind,clean_url,ingest,now,put,uid
from inbox import historical
DAYS=["понедельник","вторник","среда","четверг","пятница","суббота","воскресенье"]
def listing(raw):
    return clean_url(str(raw or "").replace("/marketplace/similar_items/","/marketplace/item/"))
def messages(labels,stamp):
    base=datetime.fromisoformat(stamp)
    if base.tzinfo is None:raise ValueError("Нужен часовой пояс компьютера")
    for label in labels:
        m=re.match(r"^В (?:(\S+) )?(\d\d?):(\d\d), от ([^:]+): ([\s\S]+)$",label)
        if not m:continue
        weekday,h,minute,name,body=m.groups()
        if re.search("создали этот чат|Meta может использовать|ожидает ответа по вашему объявлению|удалила объявление из Marketplace",body):continue
        day=base
        if weekday:
            word=weekday.lower()
            if word=="вчера":day-=timedelta(days=1)
            elif word in DAYS:
                delta=(day.weekday()-DAYS.index(word))%7
                day-=timedelta(days=delta or 7)
            elif word!="сегодня":continue
        try:t=day.replace(hour=int(h),minute=int(minute),second=0,microsecond=0)
        except ValueError:continue
        yield dict(stamp=t.isoformat(),direction="out" if name.lower()=="вы" else "in",body=body.strip())
def save(db,items,stamp):
    total=0;checked=[];unmatched=[]
    for item in items:
        route=listing(item.get('url'))
        if not route.startswith('https://www.facebook.com/'):continue
        vid=db.execute("SELECT villa FROM threads WHERE channel='messenger' AND thread=? LIMIT 1",(route,)).fetchone()
        if not vid:unmatched.append(route);continue
        parsed=list(messages(item.get('labels',[]),stamp))
        if not parsed:continue
        checked.append(route);idx={}
        seller=str(item.get('seller') or '').strip()[:160]
        title=str(item.get('title') or '').strip()[:300]
        if seller and title:
            db.execute("INSERT OR REPLACE INTO market_chats(url,seller,title) VALUES(?,?,?)",(route,seller,title))
        for m in parsed:
            sig=(m['stamp'],m['direction'],m['body']);idx[sig]=idx.get(sig,0)+1
            m.update(channel='messenger',thread=route,external_id=uid('market',*sig,idx[sig]))
            if ingest(db,m,history=historical(db,m)):total+=1
    return dict(checked=checked,unmatched=unmatched,added=total)
