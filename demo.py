"""Isolated reproducible fixtures; contains no real recipients."""
from datetime import datetime, timedelta
from core import BALI, add_villa, bind, ingest, put
from services import windows

def seed(db):
    day=(datetime.now(BALI)+timedelta(days=1)).date()
    put(db,"deadline",(day+timedelta(days=12)).isoformat())
    def villa(name,code,thread,price):
        vid=add_villa(db,dict(title=name,ref=code,source="Учебный пример",beds="2",price=price,area="Pererenan",picked=True),True)
        bind(db,"whatsapp",thread,vid)
        return vid
    key=villa("Villa Sari · сад в Переренане","TEST01","demo-sari","32 млн IDR")
    b=villa("Villa Padi · Мунггу","TEST02","demo-duo","38 млн IDR")
    villa("Villa Anggrek · Сесех","TEST03","demo-duo","39 млн IDR")
    d=villa("Villa Taman · Чемаги","TEST04","demo-taman","36 млн IDR")
    stamp=datetime.now(BALI).replace(hour=9,minute=0,second=0,microsecond=0)
    def msg(thread,text,minute):
        ingest(db,dict(channel="whatsapp",thread=thread,body=text,stamp=(stamp+timedelta(minutes=minute)).isoformat(),direction="in"))
    msg("demo-sari","Currently available now.",1)
    msg("demo-sari","You can come tomorrow at 11:00. https://maps.google.com/?q=-8.64,115.13",2)
    msg("demo-duo","TEST02: I will check with the owner for the keys.",3)
    msg("demo-duo","Rented",4)
    msg("demo-taman","Sorry, rented out",5)
    msg("demo-sari","How many months are you looking for?",6)
    windows(db,day.isoformat()+"T09:00+08:00",day.isoformat()+"T16:00+08:00","Дом")
    db.execute("INSERT OR REPLACE INTO travel VALUES(?,?,?)",("Дом","https://maps.google.com/?q=-8.64,115.13",18))
    return key

