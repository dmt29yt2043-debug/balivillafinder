import json
import sys
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app import App
from core import BALI, add_villa, put, setting
from group_feeds import drain, finish, stage
from inputs import save_source
from run_control import set_running
from search_progress import begin
from search_profile import DEFAULT_CRITERIA
from telegram_sources import candidate


class BrowserGroupFeeds(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.app = App(self.tmp.name)
        self.url = "https://www.facebook.com/groups/123/user/456"
        self.post_url = "https://www.facebook.com/groups/actualgroup/posts/789/"
        self.day = datetime.now(BALI).date().isoformat()
        with self.app.db("work") as db:
            save_source(db, {"url":self.url})
            put(db, "search_chat", "test")
            set_running(db, True)
            self.run = setting(db,"run_id")

    def post(self, **changes):
        p=dict(id="789", date=self.day, url=self.post_url, author_id="456")
        p.update(changes)
        return dict(source=self.url, group_alias="actualgroup", posts=[p])

    def test_link_and_retry_without_duplicate(self):
        with self.assertRaises(ValueError):
            stage(self.app,self.run,self.post(author_id="567"))
        stage(self.app,self.run,self.post(pending=True))
        stage(self.app,self.run,self.post(pending=True))
        self.assertEqual(drain(self.app,self.run,self.url)["pending"],1)
        with self.assertRaises(ValueError):
            finish(self.app,self.run,self.url)
        marketplace="https://www.facebook.com/marketplace/item/123456/"
        with self.app.db("work") as db:
            id_=add_villa(db,dict(title="Villa",url=marketplace))
            put(db,"original_post_ids",'["789"]')
            put(db,"run_urls",json.dumps([marketplace]))
        stage(self.app,self.run,self.post(attached_marketplace=marketplace))
        self.assertEqual(drain(self.app,self.run,self.url),dict(observed=1,scanned=1,pending=0,added=1))
        self.assertEqual(drain(self.app,self.run,self.url)["added"],1)
        finish(self.app,self.run,self.url)
        with self.app.db("work") as db:
            self.assertEqual(db.execute("select villa from listing_aliases where url=?",(self.post_url,)).fetchone()[0],id_)
            self.assertEqual(db.execute("select count(*) from source_villas where source_url=?",(self.url,)).fetchone()[0],1)

    def test_partial_pass_resumes_next_run(self):
        stage(self.app,self.run,self.post(pending=True))
        finish(self.app,self.run,self.url,"Лимит партии")
        with self.app.db("work") as db:
            put(db,"run_id","second")
            begin(db,"second")
            self.assertEqual(db.execute("select run,post_id from group_feed_posts").fetchone()[:],("second","789"))
        with self.assertRaises(ValueError):
            stage(self.app,self.run,self.post())
        stage(self.app,"second",self.post(pending=False))
        self.assertEqual(drain(self.app,"second",self.url)["scanned"],1)

    def test_recheck_uses_canonical_post_and_current_filters(self):
        source = "https://t.me/balirental"
        with self.app.db("work") as db:
            save_source(db, {"url": source})
            canonical = add_villa(db, {"title": "Original", "url": "https://t.me/anothergroup/1"})
            for post_id in (2, 3):
                original = f"{source}/{post_id}"
                add_villa(db, {"title": "Previously saved", "url": original})
                db.execute("INSERT INTO listing_aliases VALUES(?,?)", (original, canonical))
        posts = [{"id": n, "date": self.day} for n in (2, 3)]
        stage(self.app, self.run, {"source": source, "posts": posts})
        with patch("group_feeds.telegram_item", side_effect=[None, {"title":"Repost","photos":[]}]):
            self.assertEqual(drain(self.app, self.run, source), dict(observed=2,scanned=2,pending=0,added=0))
        with self.app.db("work") as db:
            self.assertEqual([r[0] for r in db.execute("SELECT villa FROM source_villas WHERE source_url=?", (source,))], [canonical])

    def test_russian_listing_forms(self):
        from datetime import date
        today=date(2026,12,10)
        def parse(text):
            return candidate("group",dict(parts=[text],date=today,photos=["photo"],number=1),DEFAULT_CRITERIA,today)
        for price in ("72 млн/мес","42 000 000 IDR в месяц","45 мл месяц"):
            self.assertIsNone(parse("Вилла в Переренане | 2 спальни\nЦена: "+price))
        self.assertIsNone(parse("Тумбак Баю | 2 спальни\nВилла недалеко от Переренана"))
        self.assertIsNone(parse("Ищу комнату на вилле в Переренане"))
        parsed=parse("Ищу соседку!\nКомната на вилле в Переренане готова к заселению. 14 млн рупий/мес")
        self.assertEqual((parsed["housing_type"],parsed["monthly_idr"]),("room",14000000))
