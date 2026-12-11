import base64
from datetime import datetime, timedelta
from pathlib import Path
import struct
import sys
import tempfile
import unittest
import zlib

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from app import App
from core import BALI, add_villa, connect, setting
from listing_maps import dimensions, save_capture
from run_control import set_running
from search_profile import FIRST_POST, rental_terms


class LeaseTerms(unittest.TestCase):
    def test_only_yearly_and_monthly_offers(self):
        for text,term,annual in [
            ("2 bedrooms. Annual rent: 225,000,000", "yearly",225000000),
            ("Priority to lease hold 20 year price 160mill/year\nOne year rent price 235mill/year","yearly",235000000),
            ("Monthly: IDR 37,000,000 - Yearly: IDR 330,000,000","",330000000),
            ("Rent yearly only, paid monthly","yearly",None),
            ("Yearly price IDR 270,000,000. Minimum term: 1 month","",270000000),
            ("Monthly or yearly rental", "",None),
            ("Yearly at 28 million per month on a yearly upfront payment","yearly",None),
            ("Minimum stay 6 months","long",None),
        ]:
            with self.subTest(text=text):
                self.assertEqual(rental_terms(dict(author_description=text)),(term,annual))
        self.assertEqual(rental_terms(dict(note="Yearly price IDR 330,000,000",monthly_idr=37000000)),("",330000000))
        self.assertEqual(rental_terms(dict(author_description="Monthly or yearly rental",lease_term="yearly"))[0],"")

    def test_saved_card_migration_and_decisions(self):
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/"work.sqlite"
            db=connect(path)
            with db:
                db.execute("DROP TABLE search_cards")
                db.execute("""CREATE TABLE search_cards(villa TEXT PRIMARY KEY,review TEXT,published TEXT,
                    monthly_idr INTEGER,shared INTEGER,reason TEXT,source_link TEXT)""")
                today=datetime.now(BALI).date()
                cases=[("year","verify","Annual rent: 225,000,000","Уточнить пин",0),
                       ("mixed","new","Monthly or yearly rent","",0),
                       ("roof","excluded","One year rent price 235mill/year","Помесячная аренда не предложена",0),
                       ("old","excluded","Yearly only","Не подходит дата или срок",(today-FIRST_POST).days+1),
                       ("rejected","rejected","Yearly only","",0),
                       ("duplicate","excluded","Yearly only","Повтор",0)]
                ids={}
                for name,review,body,reason,age in cases:
                    vid=add_villa(db,dict(title=name,area="Seseh / Cemagi" if name=="roof" else "Seseh",beds="2",author_description=body))
                    ids[name]=vid
                    db.execute("INSERT INTO search_cards VALUES(?,?,?,?,?,?,?)",(vid,review,str(today-timedelta(days=int(age))),30000000,0,reason,""))
            db.close()
            app=App(tmp)
            with app.db("work") as db:
                migrated={r["villa"]:r for r in db.execute("SELECT * FROM search_cards")}
                self.assertEqual([migrated[v]["review"] for v in ids.values()],["yearly","new","yearly","excluded","rejected","excluded"])
                self.assertIsNone(migrated[ids["year"]]["monthly_idr"])
                self.assertEqual(migrated[ids["year"]]["listed_monthly_idr"],30000000)
                self.assertEqual(migrated[ids["mixed"]]["monthly_idr"],30000000)
                self.assertEqual(db.execute("SELECT count(*) FROM drafts").fetchone()[0],0)
            for choice,expected in [("thinking","thinking"),("new","yearly"),("rejected","rejected")]:
                app.action("work","search-review",dict(villa=ids["year"],choice=choice))
                with app.db("work") as db:
                    self.assertEqual(db.execute("SELECT review FROM search_cards WHERE villa=?",(ids["year"],)).fetchone()[0],expected)

    def test_listing_map_is_independent_and_run_scoped(self):
        def chunk(tag,data):
            return struct.pack(">I",len(data))+tag+data+struct.pack(">I",zlib.crc32(tag+data))
        raw=(b"\x89PNG\r\n\x1a\n"+chunk(b"IHDR",struct.pack(">IIBBBBB",120,70,8,2,0,0,0))
             +chunk(b"IDAT",zlib.compress(bytes((120*3+1)*70)))+chunk(b"IEND",b""))
        image=base64.b64encode(raw).decode()
        with tempfile.TemporaryDirectory() as tmp:
            app=App(tmp)
            with app.db("work") as db:
                url="https://www.facebook.com/marketplace/item/12345/"
                vid=add_villa(db,dict(title="Villa",url=url))
                self.assertEqual(save_capture(db,url,image),vid)
                with self.assertRaises(ValueError):save_capture(db,url.replace("12345","12346"),image)
                with self.assertRaises(ValueError):dimensions(b"invalid")
                set_running(db,True)
                run=setting(db,"run_id")
                set_running(db,False)
            with self.assertRaises(ValueError):app.action("work","listing-map",dict(run=run,original=url,map_image=image))
            villa=next(v for v in app.state("work")["villas"] if v["id"]==vid)
            self.assertEqual(villa["facebook_map"]["source"],url)
            self.assertEqual(villa["photos"],[])
            self.assertFalse(villa["pin"])
