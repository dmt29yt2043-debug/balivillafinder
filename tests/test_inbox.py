import sqlite3
import tempfile
import unittest
from pathlib import Path
from datetime import datetime,timedelta
from core import BALI,add_villa,bind,connect,ingest,now,proposal
from inbox import queue_reply,set_status,detail,save_personal_note,review_offer,reject
from market import save
from delivery import lease,report

class InboxTests(unittest.TestCase):
    def test_whatsapp_location_enriches_existing_message_without_triggering_a_reply(self):
        from inbox import archive_read, APPLE_EPOCH
        folder=Path(self.temp.name)
        archive=sqlite3.connect(folder/"ChatStorage.sqlite")
        with archive:
            archive.executescript("""CREATE TABLE ZWACHATSESSION(Z_PK,ZGROUPINFO,ZCONTACTJID,ZCONTACTIDENTIFIER);
                CREATE TABLE ZWAMESSAGE(Z_PK,ZSTANZAID,ZISFROMME,ZMESSAGEDATE,ZTEXT,ZMESSAGETYPE,ZCHATSESSION,ZMEDIAITEM);
                CREATE TABLE ZWAMEDIAITEM(Z_PK,ZLATITUDE,ZLONGITUDE);
                INSERT INTO ZWACHATSESSION VALUES(1,NULL,'62812345678@s.whatsapp.net','');
                INSERT INTO ZWAMEDIAITEM VALUES(2,-8.64,115.13);
                INSERT INTO ZWAMESSAGE VALUES(1,'pin',0,800000000,NULL,5,1,2);""")
        archive.close()
        rows,_=archive_read(["62812345678"],APPLE_EPOCH,folder)
        actual=rows["62812345678"][0]
        self.assertEqual(actual["body"],"[Геопозиция] -8.640000, 115.130000")
        ingest(self.db,dict(actual,body="[Геопозиция]"),history=True)
        ingest(self.db,actual)
        self.assertEqual(self.db.execute("select body from messages").fetchall()[0][0],actual["body"])
        self.assertFalse(self.db.execute("select 1 from drafts").fetchone())

    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.db=connect(Path(self.temp.name)/"test.sqlite")
        self.url="https://www.facebook.com/marketplace/item/123/"
        self.v=add_villa(self.db,dict(title="Villa",phone="+62812345678",url=self.url))
    def tearDown(self):
        self.db.close()
        self.temp.cleanup()
    def test_only_reply_after_inquiry_in_same_chat_moves_the_card(self):
        from core import uid
        from inbox import inquiry_statuses
        db=self.db
        db.execute("INSERT OR REPLACE INTO search_cards(villa,review,shared) VALUES(?,'contacted',0)",(self.v,))
        phone="62812345678";bind(db,"whatsapp",phone,self.v)
        body="We liked this villa. "+self.url+" Could we stay for two full months?"
        key=queue_reply(db,self.v,"whatsapp",phone,body,uid("test-inquiry",self.v))
        db.execute("INSERT INTO browser_outreach VALUES(?,?,1)",(key,"test-run"))
        sent=datetime.now(BALI)
        def message(direction,body,offset):
            ingest(db,dict(channel="whatsapp",thread=phone,villa=self.v,direction=direction,
                           body=body,stamp=(sent+timedelta(seconds=offset)).isoformat()),history=True)
        message("in","An older exchange",-300)
        self.assertIsNone(inquiry_statuses(db)[self.v]["reply"])
        db.execute("UPDATE drafts SET state='inflight' WHERE id=?",(key,))
        message("out",body,1)
        self.assertEqual(inquiry_statuses(db)[self.v]["state"],"sent")
        self.assertIsNone(inquiry_statuses(db)[self.v]["reply"])
        message("in","Available from December 15.",5)
        self.assertEqual(inquiry_statuses(db)[self.v]["needs_reply"],1)
        message("out","Thanks!",10)
        contact=inquiry_statuses(db)[self.v]
        self.assertEqual((contact["needs_reply"],contact["last_direction"],contact["last_body"]),(0,"out","Thanks!"))
        self.assertEqual(detail(db,self.v)["contact"]["reply"],"Available from December 15.")

    def test_location_in_response_to_sent_inquiry_changes_availability(self):
        from core import uid
        db=self.db
        phone="62812345678"
        bind(db,"whatsapp",phone,self.v)
        db.execute("INSERT INTO search_cards(villa,review,shared) VALUES(?,'contacted',0)",(self.v,))
        key=queue_reply(db,self.v,"whatsapp",phone,"Is this available?",uid("asked",self.v))
        db.execute("INSERT INTO browser_outreach VALUES(?,?,1)",(key,"run"))
        db.execute("UPDATE drafts SET state='sent' WHERE id=?",(key,))
        for text,expect in [("I'll ask the owner for the location.","unknown"),("It’s located here","available")]:
            ingest(db,dict(channel="whatsapp",thread=phone,villa=self.v,direction="in",body=text,stamp=now()))
            self.assertEqual(detail(db,self.v)["available"],expect)

    def test_note_survives_status_and_rejects_stale_edits(self):
        self.assertTrue(save_personal_note(self.db,self.v,"Тихая улица","")["saved"])
        set_status(self.db,self.v,"available")
        self.assertFalse(save_personal_note(self.db,self.v,"Другой текст","")["saved"])
        self.assertEqual(detail(self.db,self.v)["personal_note"],"Тихая улица")
        self.assertTrue(save_personal_note(self.db,self.v,"","Тихая улица")["saved"])

    def test_alternative_from_closed_chat_waits_for_selection(self):
        set_status(self.db,self.v,"unavailable")
        msg=dict(channel="whatsapp",thread="62812345678",direction="in",stamp=now(),external_id="offer",
                 body="Would you like to see Villa Polly? https://www.facebook.com/marketplace/item/888/")
        ingest(self.db,msg)
        alt=self.db.execute("SELECT id FROM villas WHERE offer_review='pending'").fetchone()[0]
        self.assertEqual(self.db.execute("SELECT villa FROM messages").fetchone()[0],alt)
        ingest(self.db,dict(msg,external_id="followup",body="When can you visit?",villa=alt))
        self.assertEqual(self.db.execute("SELECT count(*) FROM drafts").fetchone()[0],0)
        review_offer(self.db,alt,"accepted")
        review_offer(self.db,alt,"accepted")
        self.assertEqual(tuple(self.db.execute("SELECT count(*),state,thread FROM drafts").fetchone()),(1,"draft",msg["thread"]))
        ingest(self.db,msg)
        self.assertEqual(self.db.execute("SELECT count(*) FROM villas").fetchone()[0],2)

    def test_skip_removes_offer_and_its_proposed_slot(self):
        v=add_villa(self.db,dict(title="New choice",phone="62812345678",alternative=True))
        p=proposal(self.db,v,(datetime.now(BALI)+timedelta(days=1)).isoformat(),"pin")
        from services import decision
        with self.assertRaises(ValueError):decision(self.db,p,"approve")
        review_offer(self.db,v,"skipped")
        self.assertEqual(self.db.execute("SELECT state FROM proposals WHERE id=?",(p,)).fetchone()[0],"revoked")
        self.assertEqual(self.db.execute("SELECT count(*) FROM drafts").fetchone()[0],0)
    def test_reject_comment_scoped_to_offer_or_viewing(self):
        v=add_villa(self.db,dict(title="Offer",alternative=True))
        reject(self.db,"offer",v,"Далеко","pending")
        reject(self.db,"offer",v,"Далеко","pending")
        p=proposal(self.db,self.v,(datetime.now(BALI)+timedelta(days=1)).isoformat(),"pin")
        with self.assertRaises(ValueError):reject(self.db,"viewing",p,"Не успею","confirmed")
        reject(self.db,"viewing",p,"Не успею","offered")
        self.assertEqual(self.db.execute("SELECT state FROM proposals WHERE id=?",(p,)).fetchone()[0],"declined")
        self.assertEqual(self.db.execute("SELECT closed FROM villas WHERE id=?",(self.v,)).fetchone()[0],0)
        self.assertEqual([tuple(r) for r in self.db.execute("SELECT kind,comment FROM rejections ORDER BY kind")],[("offer","Далеко"),("viewing","Не успею")])
    def test_dismissed_villa_cancels_existing_and_remains_dismissed(self):
        p=proposal(self.db,self.v,(datetime.now(BALI)+timedelta(days=1)).isoformat(),"entrance",channel="whatsapp",thread="62812345678")
        self.db.execute("UPDATE proposals SET state='reserved' WHERE id=?",(p,))
        set_status(self.db,self.v,"unsuitable")
        ingest(self.db,dict(channel="whatsapp",thread="62812345678",stamp=(datetime.now(BALI)+timedelta(hours=1)).isoformat(),direction="in",body="Currently available"))
        self.assertEqual(self.db.execute("SELECT available FROM villas").fetchone()[0],"unsuitable")
        self.assertEqual(self.db.execute("SELECT state FROM proposals").fetchone()[0],"revoked")
    def test_nonce_scopes_actual_delivery(self):
        args=(self.db,self.v,"messenger",self.url,"Thank you!","foo-bar-12345678")
        key=queue_reply(*args)
        self.assertEqual(key,queue_reply(*args))
        self.assertFalse(lease(self.db,"whatsapp","62812345678"))
        self.assertEqual(lease(self.db,"messenger",self.url)["id"],key)
        self.assertFalse(lease(self.db,"messenger",self.url))
        report(self.db,"messenger",self.url,key,True)
        ingest(self.db,dict(channel="messenger",thread=self.url,stamp=now(),direction="out",body="Thank you!"),history=True)
        self.assertTrue(detail(self.db,self.v)["replies"][0]["observed"])
    def test_market_links_messages_reimport(self):
        args=(self.db,[dict(url=self.url.replace("/item/","/similar_items/"),labels=["В Четверг 11:56, от Вы: Hi","В 04:26, от Dewi: Rented"])],"2026-12-04T05:00:00+03:00")
        self.assertEqual(save(*args)["added"],2)
        self.assertEqual(save(*args)["added"],0)
        self.assertEqual(detail(self.db,self.v)["messages"][0]["stamp"],"2026-12-03T16:56:00+08:00")
