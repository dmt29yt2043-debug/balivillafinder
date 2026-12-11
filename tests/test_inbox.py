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
    def test_deferred_offer_without_a_search_card_can_be_restored(self):
        from inbox import viewable_offers
        self.db.execute("UPDATE villas SET available='available',offer_review='pending' WHERE id=?",(self.v,))
        self.db.execute("DELETE FROM search_cards WHERE villa=?",(self.v,))
        for choice,expected in (("defer",True),("defer",True),("resume",False)):
            review_offer(self.db,self.v,choice)
            offer=viewable_offers(self.db)[self.v]
            self.assertEqual(bool(offer["deferred"]),expected)
            self.assertEqual(offer["offer_review"],"pending")

    def test_offers_require_availability_or_a_real_upcoming_viewing(self):
        from inbox import viewable_offers
        db=self.db
        db.execute("UPDATE villas SET offer_review='pending',visit='waiting' WHERE id=?",(self.v,))
        self.assertNotIn(self.v,viewable_offers(db))
        db.execute("UPDATE villas SET available='available' WHERE id=?",(self.v,))
        self.assertIn(self.v,viewable_offers(db))
        db.execute("UPDATE villas SET available='unknown' WHERE id=?",(self.v,))
        db.execute("INSERT INTO proposals(id,villa,start,pin,state) VALUES('p',?,'2099-01-05T10:00:00+08:00','Entrance','offered')",(self.v,))
        self.assertIn(self.v,viewable_offers(db))
        db.execute("UPDATE proposals SET state='declined' WHERE id='p'")
        self.assertNotIn(self.v,viewable_offers(db))

    def test_offer_preview_follows_both_sides_and_labels_submitted_replies(self):
        from inbox import offer_previews
        db=self.db
        phone="62812345678"
        bind(db,"whatsapp",phone,self.v)
        db.execute("UPDATE villas SET offer_review='pending' WHERE id=?",(self.v,))
        def turn(direction,body,stamp):
            ingest(db,dict(villa=self.v,channel="whatsapp",thread=phone,direction=direction,
                           body=body,stamp=stamp),history=True)
        def check(direction,body,state=""):
            preview=offer_previews(db)[self.v]
            self.assertEqual((preview["direction"],preview["body"],preview["state"]),(direction,body,state))
        turn("in","Two units are available.","2026-12-09T22:14:00+08:00")
        check("in","Two units are available.")
        key=queue_reply(db,self.v,"whatsapp",phone,"Could you send the pin?","offer-preview-test")
        db.execute("UPDATE drafts SET state='queued',stamp='2026-12-10T02:36:00Z' WHERE id=?",(key,))
        check("out","Could you send the pin?","queued")
        turn("out","Could you send the pin?","2026-12-10T10:37:00+08:00")
        check("out","Could you send the pin?")
        turn("in","Here is the location.","2026-12-10T10:37:00+08:00")
        check("in","Here is the location.")
        self.assertEqual(db.execute("SELECT offer_review FROM villas WHERE id=?",(self.v,)).fetchone()[0],"pending")

    def test_manual_send_after_failed_attempt_reconciles_once_and_preserves_later_reply(self):
        from core import reconcile_manual_sends
        phone="62812345678"
        bind(self.db,"whatsapp",phone,self.v)
        body="Thank you, I will wait for details about traffic."
        key=queue_reply(self.db,self.v,"whatsapp",phone,body,"overnight-reply")
        self.db.execute("UPDATE drafts SET state='failed' WHERE id=?",(key,))
        start=datetime.now(BALI)
        def bubble(direction,offset,text=body,thread=phone):
            return ingest(self.db,dict(channel="whatsapp",thread=thread,villa=self.v,direction=direction,
                          body=text,stamp=(start+timedelta(hours=offset)).isoformat()),history=True)
        bubble("out",-1)
        bubble("in",1)
        bubble("out",2,thread="62812349999")
        bubble("out",3,text="Different reply")
        self.assertEqual(detail(self.db,self.v)["replies"][0]["state"],"failed")
        receipt=bubble("out",8)
        bubble("in",9,text="I'll ask the owner.")
        reconcile_manual_sends(self.db)
        result=detail(self.db,self.v)
        self.assertEqual((result["replies"][0]["state"],result["replies"][0]["observed"]),("sent",receipt))
        self.assertEqual(result["messages"][-1]["body"],"I'll ask the owner.")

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
        from inbox import dismiss_reply,inquiry_statuses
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
        first=inquiry_statuses(db)[self.v]
        self.assertEqual(first["needs_reply"],1)
        dismiss_reply(db,self.v,first["last_message"],first["last_revision"])
        dismissed=detail(db,self.v)["contact"]
        self.assertEqual((dismissed["needs_reply"],dismissed["last_direction"],dismissed["last_body"]),
                         (0,"in","Available from December 15."))
        message("in","Entrance is on the left.",7)
        dismiss_reply(db,self.v,first["last_message"],first["last_revision"])
        self.assertEqual(inquiry_statuses(db)[self.v]["needs_reply"],1)
        message("out","Thanks!",10)
        contact=inquiry_statuses(db)[self.v]
        self.assertEqual((contact["needs_reply"],contact["last_direction"],contact["last_body"]),(0,"out","Thanks!"))
        self.assertEqual(detail(db,self.v)["contact"]["reply"],"Entrance is on the left.")

    def test_inquiry_follows_messages_across_linked_chats_for_one_villa(self):
        from inbox import dismiss_reply,inquiry_statuses
        db=self.db
        messenger=bind(db,"messenger","https://www.facebook.com/messages/t/123/",self.v)
        phone=bind(db,"whatsapp","62812345678",self.v)
        db.execute("INSERT INTO search_cards(villa,review,shared) VALUES(?,'contacted',0)",(self.v,))
        inquiry=queue_reply(db,self.v,"messenger",messenger,"Available?","first-inquiry-123")
        db.execute("INSERT INTO browser_outreach VALUES(?,?,1)",(inquiry,"run"))
        db.execute("UPDATE drafts SET state='sent' WHERE id=?",(inquiry,))
        start=datetime.now(BALI).replace(microsecond=0)
        def stamp(minutes):return (start+timedelta(minutes=minutes)).isoformat()
        def turn(channel,thread,text,minutes,direction="in",villa=None):
            return ingest(db,dict(villa=villa or self.v,channel=channel,thread=thread,direction=direction,
                                  body=text,stamp=stamp(minutes)),history=True)

        turn("messenger",messenger,"I texted you on WhatsApp",1)
        turn("whatsapp",phone,"See you tomorrow",2)
        sent=queue_reply(db,self.v,"whatsapp",phone,"ok. thank you","whatsapp-reply-123")
        db.execute("UPDATE drafts SET state='queued',stamp=? WHERE id=?",(stamp(3),sent))
        preview=inquiry_statuses(db)[self.v]
        self.assertEqual((preview["last_body"],preview["delivery_state"],preview["needs_reply"]),("ok. thank you","queued",0))
        db.execute("UPDATE drafts SET state='inflight' WHERE id=?",(sent,))
        outgoing=turn("whatsapp",phone,"ok. thank you",3,"out")
        other=add_villa(db,dict(title="Other villa",phone=phone))
        turn("whatsapp",phone,"A different listing",4,villa=other)
        preview=detail(db,self.v)["contact"]
        self.assertEqual((preview["channel"],preview["reply_channel"],preview["reply"]),("messenger","whatsapp","See you tomorrow"))
        self.assertEqual((preview["last_message"],preview["last_direction"],preview["needs_reply"]),(outgoing,"out",0))
        last=turn("messenger",messenger,"When will you arrive?",5)
        self.assertEqual(inquiry_statuses(db)[self.v]["needs_reply"],1)
        dismiss_reply(db,self.v,last,1)
        self.assertEqual(detail(db,self.v)["contact"]["needs_reply"],0)

    def test_manual_viewing_agreement_survives_reload_and_respects_calendar(self):
        from inbox import villa_status
        set_status(self.db,self.v,"available")
        set_status(self.db,self.v,"viewing_agreed")
        current=detail(self.db,self.v)
        self.assertEqual((current["manual_viewing"],current["available"]),(1,"available"))
        self.assertFalse(self.db.execute("SELECT 1 FROM proposals").fetchone())
        set_status(self.db,self.v,"clear_viewing_agreement")
        self.assertEqual(villa_status(self.db,self.v)["manual_viewing"],0)
        set_status(self.db,self.v,"viewing_agreed")
        self.db.execute("UPDATE villas SET visit='confirmed' WHERE id=?",(self.v,))
        set_status(self.db,self.v,"clear_viewing_agreement")
        self.assertEqual(villa_status(self.db,self.v)["visit"],"confirmed")
        self.assertEqual(villa_status(self.db,self.v)["manual_viewing"],0)
        set_status(self.db,self.v,"rented")
        with self.assertRaises(ValueError):
            set_status(self.db,self.v,"viewing_agreed")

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
        body="  Спасибо!\n\nI’ll check on Thursday. 🙂\n"
        args=(self.db,self.v,"messenger",self.url,body,"foo-bar-12345678")
        key=queue_reply(*args)
        self.assertEqual(key,queue_reply(*args))
        self.assertFalse(lease(self.db,"whatsapp","62812345678"))
        self.assertEqual(lease(self.db,"messenger",self.url),{"id":key,"body":body})
        self.assertFalse(lease(self.db,"messenger",self.url))
        report(self.db,"messenger",self.url,key,True)
        ingest(self.db,dict(channel="messenger",thread=self.url,stamp=now(),direction="out",body=body.strip()),history=True)
        self.assertTrue(detail(self.db,self.v)["replies"][0]["observed"])
    def test_market_links_messages_reimport(self):
        args=(self.db,[dict(url=self.url.replace("/item/","/similar_items/"),labels=["В Четверг 11:56, от Вы: Hi","В 04:26, от Dewi: Rented"])],"2026-12-04T05:00:00+03:00")
        self.assertEqual(save(*args)["added"],2)
        self.assertEqual(save(*args)["added"],0)
        self.assertEqual(detail(self.db,self.v)["messages"][0]["stamp"],"2026-12-03T16:56:00+08:00")
