import sys
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from app import App
from core import BALI, add_villa, setting
from run_control import batch_items


class RunTests(unittest.TestCase):
    def test_interval_survives_restart_coalesces_and_returns_to_manual(self):
        from core import put
        from update_schedule import read
        app=self.app
        cfg=lambda kind,minutes:app.action("work","update-schedule",dict(kind=kind,minutes=minutes))
        self.assertEqual(cfg("chats",10)["search"]["minutes"],0)
        cfg("search",120)
        with self.assertRaises(ValueError):cfg("search",True)
        app=App(self.temp.name)
        earlier=(datetime.now(BALI)-timedelta(hours=4)).isoformat()
        with app.db("work") as db:
            self.assertEqual(read(db)["search"]["minutes"],120)
            put(db,"next:search",earlier)
            put(db,"next:chats",earlier)
            put(db,"contact_transport","browser")
        with patch("app.scan_sources"):
            app.tick()
            with app.db("work") as db:
                first=setting(db,"run_id")
                self.assertTrue(first)
                self.assertEqual(db.execute("SELECT count(*) FROM chat_refresh").fetchone()[0],1)
                put(db,"next:search",earlier)
            app.tick()
            with app.db("work") as db:self.assertEqual(setting(db,"run_id"),first)
            app.action("work","stop-run",{})
            cfg("chats",10)
            with app.db("work") as db:put(db,"next:chats",earlier)
            app.tick()
            cfg("chats",0)
            app.tick()
        with app.db("work") as db:
            self.assertEqual(setting(db,"paused"),"1")
            self.assertEqual(db.execute("SELECT count(*) FROM chat_refresh").fetchone()[0],2)
            self.assertEqual(read(db),dict(chats=dict(minutes=0,next=""),search=dict(minutes=0,next="")))

    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.app=App(self.temp.name)
        self.url="https://www.facebook.com/marketplace/item/100/"
        self.today=datetime.now(BALI).date()

    def insert(self,**fields):
        item=dict(title="Pererenan · Private room in a shared villa",url=self.url,
                  published_on=self.today.isoformat(),photos=["https://example.com/kitchen.jpg"])
        with self.app.db("work") as db:return add_villa(db,dict(item,**fields),True)

    def test_intake_counts_first_import_once_across_sources_and_bali_midnight(self):
        from inputs import store_results
        with self.app.db("work") as db:
            def source(url,title):
                db.execute("INSERT INTO sources(url,title,mode) VALUES(?,?,'review')",(url,title))
                return dict(url=url,title=title,mode="review",description="")
            a=source("https://t.me/first","Первая лента")
            b=source("https://t.me/second","Вторая лента")
            item=dict(title="Villa",url=self.url)
            with patch("core.now",return_value="2026-12-09T15:59:59Z"):
                store_results(db,a,[item])
            with patch("core.now",return_value="2026-12-09T16:00:00Z"):
                store_results(db,b,[item,dict(item,url=self.url.replace("/100/","/101/"))])
            db.execute("UPDATE villas SET closed=1")
        self.assertEqual(self.app.state("work")["source_intake"],[
            dict(day="2026-12-09",source=a["url"],title=a["title"],count=1),
            dict(day="2026-12-10",source=b["url"],title=b["title"],count=1)])

    def test_screening_history_deduplicates_within_day_and_preserves_prior_days(self):
        import source_intake
        from core import put
        src={"url":"https://t.me/source","title":"Источник"}
        with self.app.db("work") as db:
            put(db,"progress_started","2026-12-10T15:00:00Z")
            source_intake.observe(db,src,["one","two","three"])
            source_intake.review(db,src,"one","match")
            source_intake.review(db,src,"two","failed")
            source_intake.observe(db,src,["one","two"])
            put(db,"progress_started","2026-12-10T16:00:00Z")
            source_intake.observe(db,src,["one"])
            source_intake.review(db,src,"one","yearly")
            self.assertEqual(source_intake.screening_history(db),[
                dict(day="2026-12-10",source=src["url"],title=src["title"],seen=3,checked=1,matched=1),
                dict(day="2026-12-11",source=src["url"],title=src["title"],seen=1,checked=1,matched=1)])

    def test_stop_cancels_queued_messages_and_does_not_resume_on_reopen(self):
        a=self.app
        self.assertTrue(a.state("work")["paused"])
        a.action("work","start-run",{})
        run=a.bridge_call("run-status",{})["run"]
        a.action("work","start-run",{})
        self.assertEqual(a.bridge_call("run-status",{})["run"],run)
        v=self.insert()
        args=dict(villa=v,choice="contact")
        key=a.action("work","search-review",args)["id"]
        self.assertEqual(a.action("work","search-review",args),{})
        a.action("work","stop-run",{})
        self.assertTrue(App(self.temp.name).state("work")["paused"])
        a.action("work","start-run",{})
        self.assertEqual(a.bridge_call("manual-routes",{})["routes"],[])
        with a.db("work") as db:
            row=db.execute("SELECT * FROM drafts WHERE id=?",(key,)).fetchone()
            self.assertEqual(row["state"],"superseded")
            self.assertIn("six-month-old daughter",row["body"])
            self.assertIn("monthly rent",row["body"])
            self.assertEqual(db.execute("SELECT review FROM search_cards WHERE villa=?",(v,)).fetchone()[0],"new")

    def test_inflight_receipt_survives_stop_without_retry(self):
        self.app.action("work","start-run",{})
        v=self.insert()
        route=dict(channel="messenger",thread=self.url)
        run=self.app.bridge_call("run-status",{})["run"]
        key=self.app.action("work","search-review",dict(villa=v,choice="contact"))["id"]
        self.assertEqual(self.app.bridge_call("manual-lease",dict(route,run=run))["id"],key)
        permit=dict(route,run=run,id=key)
        self.assertTrue(self.app.bridge_call("send-permit",permit)["allowed"])
        self.app.action("work","stop-run",{})
        self.assertFalse(self.app.bridge_call("send-permit",permit)["allowed"])
        self.app.bridge_call("receipt",dict(route,id=key,verified=True))
        self.app.action("work","start-run",{})
        self.assertFalse(self.app.bridge_call("send-permit",permit)["allowed"])
        self.assertFalse(self.app.bridge_call("manual-routes",{})["routes"])
        with self.app.db("work") as db:self.assertEqual(db.execute("SELECT state FROM drafts WHERE id=?",(key,)).fetchone()[0],"sent")

    def test_busy_browser_queue_expiry_explicit_retry_and_receipt(self):
        import outreach
        from core import bind, put, now
        self.app.action("work","start-run",{})
        vid=self.insert()
        thread="https://www.facebook.com/messages/e2ee/t/123456"
        body="Thank you!\n\nCould you share the villa’s map pin?"
        with self.app.db("work") as db:
            run=setting(db,"run_id")
            put(db,"contact_transport","browser")
            put(db,"search_chat","fixture")
            bind(db,"messenger",thread,vid)
        with patch("outreach.threading.Thread") as worker:
            data=dict(villa=vid,channel="messenger",thread=thread,body=body,nonce="stable-fixture-nonce")
            key=self.app.action("work","manual-reply",data)["id"]
            self.assertEqual(self.app.action("work","manual-reply",data)["id"],key)
            self.assertEqual(worker.call_count,1)
            with patch("outreach.notify",return_value="unconfirmed"):
                outreach.wake(self.app,run,"fixture",key)
            def job(action,**kw):
                with self.app.db("work") as db:return outreach.execute(db,run,key,action,**kw)
            state=job("status")
            self.assertEqual(state["state"],"queued")
            self.assertEqual(state["expires"],"")
            route=dict(channel="messenger",thread=thread)
            with self.app.db("work") as db:
                db.execute("DELETE FROM browser_reply_dispatch WHERE id=?",(key,))  # Legacy job with a deadline.
                db.execute("UPDATE manual_replies SET expires=? WHERE id=?",(now(),key))
            self.assertFalse(job("claim",**route)["claimed"])
            self.assertEqual(job("status")["state"],"expired")
            detail=self.app.action("work","villa-detail",dict(villa=vid))
            self.assertTrue(detail["replies"][0]["retry_reply"])
            retry=dict(villa=vid,retry=key)
            self.assertEqual(self.app.action("work","manual-reply",retry)["state"],"queued")
            self.assertEqual(self.app.action("work","manual-reply",retry)["state"],"queued")
            self.assertEqual(worker.call_count,2)
            with self.assertRaises(ValueError):job("claim",channel="messenger",thread=thread+"7")
            self.assertEqual(job("claim",**route),{"claimed":True,"body":body})
            self.assertFalse(job("claim",**route)["claimed"])
            with self.app.db("work") as db:
                db.execute("UPDATE manual_replies SET expires=? WHERE id=?",(now(),key))
            self.assertEqual(job("status")["state"],"uncertain")
            self.assertEqual(self.app.action("work","manual-reply",retry)["state"],"uncertain")
            self.assertTrue(job("sent")["sent"])
            self.assertTrue(job("sent")["sent"])
            self.assertEqual(self.app.action("work","manual-reply",retry)["state"],"sent")
            self.assertEqual(worker.call_count,2)
            detail=self.app.action("work","villa-detail",dict(villa=vid))
            self.assertEqual([m["body"] for m in detail["messages"]],[body])
            self.assertTrue(detail["replies"][0]["observed"])

    def test_browser_reply_survives_dispatch_failure_restart_and_new_search(self):
        import outreach
        from core import bind, put
        a=self.app
        a.action("work","start-run",{})
        vid=self.insert()
        route=dict(channel="whatsapp",thread="628123456789")
        with a.db("work") as db:
            run=setting(db,"run_id")
            put(db,"contact_transport","browser")
            put(db,"search_chat","fixture")
            bind(db,route["channel"],route["thread"],vid)
        with patch("outreach.threading.Thread"):
            key=a.action("work","manual-reply",dict(villa=vid,body="Is it quiet?",nonce="durable-reply",**route))["id"]
        with patch("outreach.notify",return_value="failed") as notify:
            outreach.wake_pending(a)
            outreach.wake_pending(a)
            self.assertEqual(notify.call_count,1)
        with a.db("work") as db:
            db.execute("UPDATE drafts SET stamp='2026-01-01T00:00:00+08:00' WHERE id=?",(key,))
            db.execute("UPDATE browser_reply_dispatch SET next_attempt='2026-01-01T00:00:00+08:00' WHERE id=?",(key,))
            put(db,"run_id","new-search")
        restarted=App(self.temp.name)
        with patch("outreach.notify",return_value="queued") as notify:
            outreach.wake_pending(restarted)
            outreach.wake_pending(restarted)
            self.assertEqual(notify.call_count,1)
        with restarted.db("work") as db:
            status=outreach.execute(db,run,key,"status")
        self.assertTrue(status["active"])
        self.assertEqual((status["state"],status["expires"]),("queued",""))
        self.assertTrue(restarted.action("work","villa-detail",dict(villa=vid))["replies"][0]["cancel_reply"])
        with restarted.db("work") as db:
            self.assertTrue(outreach.execute(db,run,key,"claim",**route)["claimed"])
        with self.assertRaises(ValueError):
            restarted.action("work","manual-reply",dict(villa=vid,cancel=key))
        with restarted.db("work") as db:
            self.assertFalse(outreach.execute(db,run,key,"claim",**route)["claimed"])

    def test_cancel_browser_reply_prevents_late_claim(self):
        import outreach
        from core import bind, put
        a=self.app
        a.action("work","start-run",{})
        vid=self.insert()
        route=dict(channel="whatsapp",thread="628123456789")
        with a.db("work") as db:
            run=setting(db,"run_id")
            put(db,"contact_transport","browser")
            put(db,"search_chat","fixture")
            bind(db,route["channel"],route["thread"],vid)
        with patch("outreach.threading.Thread"):
            key=a.action("work","manual-reply",dict(villa=vid,body="Is it quiet?",nonce="cancel-fixture",**route))["id"]
        self.assertEqual(a.action("work","manual-reply",dict(villa=vid,cancel=key))["state"],"superseded")
        with a.db("work") as db:
            self.assertFalse(outreach.execute(db,run,key,"claim",**route)["claimed"])

    def test_first_inquiry_runs_after_five_contacts_and_legacy_queue_recovers_once(self):
        import outreach
        from core import put,now
        from run_control import set_running
        a=self.app
        a.action("work","start-run",{})
        vid=self.insert()
        with a.db("work") as db:
            run=setting(db,"run_id")
            put(db,"contact_transport","browser")
            put(db,"search_chat","fixture")
            for n in range(5):
                key=f"earlier-{n}"
                db.execute("INSERT INTO drafts(id,villa,channel,thread,state,stamp) VALUES(?,?,'whatsapp',?,'sent',?)",(key,key,key,now()))
                db.execute("INSERT INTO manual_replies(id,expires) VALUES(?,'')",(key,))
                db.execute("INSERT INTO browser_outreach VALUES(?,'previous-run',1)",(key,))
        key=a.action("work","search-review",dict(villa=vid,choice="contact"))["id"]
        with a.db("work") as db:
            row=db.execute("SELECT state,expires,error FROM drafts JOIN manual_replies USING(id) WHERE id=?",(key,)).fetchone()
            self.assertEqual(tuple(row[:2]),("queued",""))
            self.assertEqual(row["error"],"")
            db.execute("UPDATE manual_replies SET error='Лимит первых обращений за 24 часа. Отправка возможна с 21:55.' WHERE id=?",(key,))
            db.execute("UPDATE browser_reply_dispatch SET next_attempt='2099-01-01' WHERE id=?",(key,))
            outreach.recover_outbox(db)
            self.assertLessEqual(db.execute("SELECT next_attempt FROM browser_reply_dispatch WHERE id=?",(key,)).fetchone()[0],now())
            db.execute("DELETE FROM browser_reply_dispatch WHERE id=?",(key,))
            db.execute("UPDATE drafts SET state='expired' WHERE id=?",(key,))
            db.execute("UPDATE manual_replies SET expires=? WHERE id=?",(now(),key))
            put(db,"run_id","different-run")
        a.outbox_ready.clear()
        with patch("refresh.threading.Thread"):
            a.action("work","refresh-chats",{})
            a.action("work","refresh-chats",{})
        self.assertTrue(a.outbox_ready.is_set())
        with a.db("work") as db:
            self.assertEqual(db.execute("SELECT count(*) FROM browser_reply_dispatch WHERE id=?",(key,)).fetchone()[0],1)
        with a.db("work") as db:
            set_running(db,False)
            self.assertEqual(db.execute("SELECT state FROM drafts WHERE id=?",(key,)).fetchone()[0],"queued")
            set_running(db,True)
            db.execute("UPDATE browser_reply_dispatch SET next_attempt=? WHERE id=?",(now(),key))
        with patch("outreach.notify",return_value="queued") as notify:
            outreach.wake_pending(a)
            outreach.wake_pending(a)
            notify.assert_called_once()
        with a.db("work") as db:self.assertTrue(outreach.execute(db,run,key,"claim","messenger",self.url)["claimed"])
        with a.db("work") as db:self.assertFalse(outreach.execute(db,run,key,"claim","messenger",self.url)["claimed"])

    def test_refresh_checks_uncertain_first_send_before_retrying(self):
        import browser_inbox,outreach
        from core import put,now
        a=self.app
        a.action("work","start-run",{})
        vid=self.insert()
        with a.db("work") as db:
            run=setting(db,"run_id")
            put(db,"contact_transport","browser")
            put(db,"search_chat","fixture")
        key=a.action("work","search-review",dict(villa=vid,choice="contact"))["id"]
        with a.db("work") as db:outreach.execute(db,run,key,"claim","messenger",self.url)
        with a.db("work") as db:
            db.execute("UPDATE drafts SET state='uncertain' WHERE id=?",(key,))
        with patch("refresh.threading.Thread"):
            job=a.action("work","refresh-chats",{})["id"]
        def check(action,**kw):
            with a.db("work") as db:return browser_inbox.execute(db,run,job,action,**kw)
        self.assertEqual(check("list")["verify_outgoing"][0]["id"],key)
        with self.assertRaises(ValueError):check("missing",key=key,channel="messenger",thread=self.url+"another")
        with a.db("work") as db:self.assertFalse(outreach.execute(db,run,key,"claim","messenger",self.url)["claimed"])
        self.assertTrue(check("missing",key=key,channel="messenger",thread=self.url)["requeued"])
        self.assertFalse(check("missing",key=key,channel="messenger",thread=self.url)["requeued"])
        with a.db("work") as db:
            self.assertTrue(outreach.execute(db,run,key,"claim","messenger",self.url)["claimed"])

    def test_russian_telegram_post_resolves_author_before_first_send(self):
        import json
        import outreach
        from core import ingest,now,put
        a=self.app
        a.action("work","start-run",{})
        post="https://t.me/balichatarenda/12345"
        vid=self.insert(url=post,phone="628123456789",housing_type="room")
        with a.db("work") as db:
            run=setting(db,"run_id")
            put(db,"contact_transport","browser")
            put(db,"search_chat","fixture")
            db.execute("INSERT INTO sources(url,title) VALUES('https://t.me/another_group','Другой канал')")
        key=a.action("work","search-review",dict(villa=vid,choice="contact"))["id"]
        def job(action,**kw):
            with a.db("work") as db:return outreach.execute(db,run,key,action,**kw)
        s=job("status")
        self.assertTrue(s["active"])
        self.assertEqual((s["channel"],s["thread"]),("telegram",post))
        self.assertIn(post,s["body"])
        self.assertIn("дочкой",s["body"])
        self.assertIn("Здравствуйте",s["body"])
        with a.db("work") as db:self.assertFalse(db.execute("SELECT 1 FROM threads WHERE channel='telegram'").fetchone())
        for thread in ("https://t.me/balichatarenda","https://t.me/another_group","https://t.me/RentNoticesBot",
                       "https://web.telegram.org/k/#-10012345678",post):
            with self.assertRaises(ValueError):job("claim",channel="telegram",thread=thread,author_post=post)
        route=dict(channel="telegram",thread="https://web.telegram.org/k/#12345678")
        with self.assertRaises(ValueError):job("claim",author_post=post+"9",**route)
        self.assertTrue(job("claim",author_post=post,**route)["claimed"])
        self.assertFalse(job("claim",author_post=post,**route)["claimed"])
        self.assertTrue(job("sent")["sent"])
        with a.db("work") as db:
            self.assertTrue(db.execute("SELECT 1 FROM threads WHERE channel='telegram' AND thread=? AND villa=?",(route["thread"],vid)).fetchone())
            ingest(db,dict(route,villa=vid,stamp=now(),direction="in",body="На какой срок хотите снять?"),history=True)
        args=dict(villa=vid,**route)
        self.assertIn("до двух месяцев",a.action("work","suggest-reply",args)["body"])
        with patch("reply_suggestions.write_from_notes",return_value="Спасибо! Пришлите точку на карте.") as writer:
            a.action("work","compose-reply",dict(args,notes="попроси точку"))
        self.assertEqual(json.loads(writer.call_args.args[0])["reply_language"],"Russian")
        with patch("outreach.threading.Thread"):
            reply=a.action("work","manual-reply",dict(args,body="Мой точный текст!",nonce="reply-to-tg-author"))["id"]
        with a.db("work") as db:
            self.assertEqual(outreach.execute(db,run,reply,"claim",**route)["body"],"Мой точный текст!")

    def test_stop_blocks_scheduled_refresh_and_requested_source(self):
        a=self.app
        a.action("work","sources",{"url":"https://www.facebook.com/marketplace/","description":"Seseh"})
        a.action("work","watch-offers",{"enabled":True})
        with patch("app.scan_sources",side_effect=AssertionError("scanned")),patch("app.refresh.begin",side_effect=AssertionError("messaged")):
            a.tick()
        self.assertFalse(a.bridge_call("source-plan",{}))
        self.assertTrue(a.bridge_call("refresh-plan",{"version":2})["stopped"])
        with self.assertRaises(ValueError):a.action("work","refresh-chats",{})

    def test_retry_previous_run_reply_in_confirmed_marketplace_conversation(self):
        self.check_listing_reply(self.url)

    def test_retry_previous_run_reply_in_confirmed_group_post_conversation(self):
        self.check_listing_reply("https://www.facebook.com/groups/monthlyrentals/posts/9876/")

    def check_listing_reply(self, url):
        import outreach
        from core import bind, ingest, now, put
        a=self.app
        a.action("work","start-run",{})
        vid=self.insert(url=url)
        route=dict(channel="messenger",thread=url)
        with a.db("work") as db:
            old_run=setting(db,"run_id")
            put(db,"contact_transport","browser")
            put(db,"search_chat","fixture")
            bind(db,"messenger",url,vid)
        body="Thank you. Could you send the pin?"
        with patch("outreach.threading.Thread"):
            key=a.action("work","manual-reply",dict(villa=vid,nonce="marketplace-reply",body=body,**route))["id"]
            with a.db("work") as db:
                db.execute("UPDATE drafts SET state='expired' WHERE id=?",(key,))
                put(db,"run_id","current-run")
            self.assertTrue(a.action("work","villa-detail",dict(villa=vid))["replies"][0]["retry_reply"])
            self.assertEqual(a.action("work","manual-reply",dict(villa=vid,retry=key))["state"],"queued")
        with a.db("work") as db:
            self.assertEqual(outreach.selected(db,"current-run",key)["job_run"],"current-run")
            with self.assertRaises(ValueError):outreach.selected(db,old_run,key)
        for attempted in (route,dict(channel="messenger",thread="https://www.facebook.com/marketplace/item/101/")):
            with self.assertRaises(ValueError),a.db("work") as db:
                outreach.execute(db,"current-run",key,"claim",**attempted)
        with a.db("work") as db:
            ingest(db,dict(route,villa=vid,stamp=now(),direction="out",body="Hello! "+url),history=True)
        with a.db("work") as db:
            self.assertEqual(outreach.execute(db,"current-run",key,"claim",**route),{"claimed":True,"body":body})
        with a.db("work") as db:
            self.assertFalse(outreach.execute(db,"current-run",key,"claim",**route)["claimed"])
        with a.db("work") as db:
            self.assertTrue(outreach.execute(db,"current-run",key,"sent")["sent"])

    def test_logs_keep_previous_messenger_check_when_whatsapp_refreshes_alone(self):
        import refresh
        from core import now
        with self.app.db("work") as db:
            db.execute("INSERT INTO chat_refresh(id,started) VALUES('manual',?)",(now(),))
            refresh.finish(db,"manual","messenger",{"state":"done","checked":4,"total":4,"added":2})
            db.execute("INSERT INTO chat_refresh(id,started) VALUES('auto',?)",(now(),))
            refresh.finish(db,"auto","messenger",{"state":"offline"})
            refresh.finish(db,"auto","whatsapp",{"state":"done","checked":3,"total":3,"added":0})
            report=refresh.summary(db)
            self.assertEqual(report["id"],"auto")
            self.assertEqual(report["messenger"]["state"],"offline")
            self.assertEqual(report["messenger"]["previous"]["checked"],4)
            self.assertEqual(report["messenger"]["previous"]["added"],2)

    def test_combined_refresh_freezes_real_chats_and_keeps_manual_results(self):
        import browser_inbox,refresh
        from core import bind,ingest,now,put
        app=self.app
        app.action("work","start-run",{})
        v=self.insert()
        phone="628123456789";fb="https://www.facebook.com/messages/t/12345"
        with app.db("work") as db:
            run=setting(db,"run_id")
            put(db,"contact_transport","browser");put(db,"search_chat","mock")
            bind(db,"whatsapp","628999999999",v)
            for ch,address in (("whatsapp",phone),("messenger",fb)):
                bind(db,ch,address,v)
                ingest(db,dict(channel=ch,thread=address,villa=v,direction="out",stamp=now(),body="Hello"),history=True)
        with patch("refresh.threading.Thread") as worker:
            report=app.action("work","refresh-chats",{})
            job=report["id"]
            self.assertEqual({report[ch]["state"] for ch in ("whatsapp","messenger")},{"pending"})
            self.assertEqual(app.action("work","refresh-chats",{})["id"],job)
            self.assertEqual(worker.call_count,1)
        with app.db("work") as db:
            self.assertEqual(refresh.whatsapp_threads(db),[phone])
            self.assertEqual(browser_inbox.execute(db,run,job,"list")["channels"],{phone:"whatsapp",fb:"messenger"})
        with app.db("work") as db:
            browser_inbox.execute(db,run,job,"save",[dict(thread=fb,stamp=now(),body="Here is the address")])
        for _ in range(2):
            with app.db("work") as db:
                browser_inbox.execute(db,run,job,"checked",channel="messenger",thread=fb)
        with app.db("work") as db:
            plan=browser_inbox.execute(db,run,job,"list")
            self.assertEqual(plan["channels"],{phone:"whatsapp"})
            self.assertEqual(plan["already_checked"],{"messenger":1})
            self.assertEqual(refresh.summary(db)["messenger"]["checked"],1)
        with app.db("work") as db:
            browser_inbox.execute(db,run,job,"finish",channel="messenger",checked=1)
            status=refresh.summary(db)
            self.assertEqual(status["messenger"]["added"],1)
            self.assertEqual(status["whatsapp"]["state"],"pending")
        with app.db("work") as db:
            browser_inbox.execute(db,run,job,"finish",channel="whatsapp",checked=0,reason="Чат не открылся")
            db.execute("INSERT INTO chat_refresh(id,started) VALUES('background',?)",(now(),))
            self.assertEqual(refresh.summary(db)["id"],job)
            self.assertEqual(refresh.summary(db)["whatsapp"]["state"],"partial")
        with app.db("work") as db:self.assertFalse(browser_inbox.execute(db,run,job,"list")["active"])

    def test_defer_conversation_and_restore_without_outreach(self):
        app=self.app
        app.action("work","start-run",{})
        villa=self.insert()
        with app.db("work") as db:db.execute("UPDATE search_cards SET review='contacted' WHERE villa=?",(villa,))
        for choice,expected in (("thinking",1),("new",0)):
            app.action("work","search-review",dict(villa=villa,choice=choice))
            s=app.state("work");card=s["search_cards"][0]
            self.assertEqual((card["review"],card["deferred"]),("contacted",expected))
            self.assertFalse(s["drafts"])

    def test_monthly_rent_unknown_dates_and_run_limit(self):
        self.app.action("work","start-run",{})
        self.insert(title="Two-bedroom villa Pererenan",monthly_idr=40_000_000)
        self.insert(url=self.url+"?old",published_on=(self.today-timedelta(days=9)).isoformat())
        second=self.insert(url=self.url.replace("100","200"),monthly_idr=41_000_000)
        with self.app.db("work") as db:
            self.assertEqual(db.execute("SELECT review FROM search_cards WHERE villa=?",(second,)).fetchone()[0],"excluded")
            items=[{"url":"https://www.facebook.com/marketplace/item/"+str(i)+"/"} for i in range(20)]
            self.assertEqual(len(batch_items(db,items[:10])),10)
            self.assertEqual(len(batch_items(db,items[10:])),5)
            self.assertFalse(batch_items(db,[items[-1]]))

    def test_saved_criteria_apply_to_the_next_search_and_its_sources(self):
        from direct_search import execute
        from search_profile import DEFAULT_CRITERIA

        app=self.app
        app.action("work","start-run",{})
        run=app.state("work")["run_id"]
        profile=dict(DEFAULT_CRITERIA,areas=["Berawa"],housing=["apartment"],bedrooms=["3"],
                     monthly_idr=45_000_000,published_from=self.today.isoformat(),
                     move_in_by=(self.today+timedelta(days=14)).isoformat())
        app.action("work","search-criteria",profile)
        self.assertEqual(execute(app,run,"status")["areas"],["Seseh","Pererenan"])
        app.action("work","stop-run",{})
        app.action("work","start-run",{})
        run=app.state("work")["run_id"]
        self.assertEqual(execute(app,run,"status")["monthly_idr"],45_000_000)
        self.assertEqual(execute(app,run,"status")["published_from"],profile["published_from"])
        self.assertIn("Berawa",execute(app,run,"source","Berawa")["source_url"])
        with self.assertRaises(ValueError):execute(app,run,"source","Seseh")
        fits=self.insert(title="Apartment in Berawa",area="Berawa",beds="3",monthly_idr=45_000_000)
        expensive=self.insert(url=self.url.replace("100","200"),title="Apartment in Berawa",area="Berawa",beds="3",monthly_idr=46_000_000)
        with app.db("work") as db:
            self.assertEqual(db.execute("SELECT review FROM search_cards WHERE villa=?",(fits,)).fetchone()[0],"new")
            self.assertEqual(db.execute("SELECT review FROM search_cards WHERE villa=?",(expensive,)).fetchone()[0],"excluded")

    def test_new_candidates_dates_rates_and_shared_room_disclosure(self):
        self.app.action("work","start-run",{})
        items=[
            ("new",{"title":"Pererenan · 2 bedroom villa", "monthly_idr":40_000_000}),
            ("new",{"title":"Pererenan · 2 bedroom villa","note":"Available from December 17"}),
            ("excluded",{"title":"Pererenan · 2 bedroom villa","note":"Available from December 18"}),
            ("excluded",{"published_on":"2026-12-01"}),
            ("new",{"published_on":"2026-12-02"}),
            ("excluded",{"title":"3 bedroom villa in Seseh"}),
            ("verify",{"published_on":None}),
            ("verify",{"published_on":None,"note":"Опубликовано больше недели назад"}),
            ("excluded",{"monthly_idr":None,"note":"Monthly: RP 43 million"}),
            ("new",{"published_on":None,"note":"Опубликовано около часа назад"}),
        ]
        for i,(expected,values) in enumerate(items):
            with self.subTest(values=values):
                vid=self.insert(url=f"https://www.facebook.com/marketplace/item/{300+i}/",**values)
                with self.app.db("work") as db:
                    card=db.execute("SELECT * FROM search_cards WHERE villa=?",(vid,)).fetchone()
                    self.assertEqual(card["review"],expected)
                    if i==0:
                        from search_profile import first_message
                        self.assertNotIn("six-month-old daughter",first_message({"url":"","title":"Our house"},card["shared"],card["monthly_idr"]))

    def test_progress_tracks_completed_items_and_survives_stop(self):
        app=self.app
        progress=lambda:app.state("work")["search_progress"]
        app.action("work","start-run",{})
        self.assertEqual(progress()["phase"],"offline")
        run=app.bridge_call("refresh-plan",{"version":2})["run"]
        self.assertEqual(progress()["phase"],"waiting")
        src=app.bridge_call("source-plan",{"run":run})
        self.assertEqual(progress()["phase"],"searching")
        app.bridge_call("reserve-listing",dict(run=run,url=self.url))
        self.assertEqual((progress()["phase"],progress()["checked"],progress()["reserved"]),("reading",0,1))
        listing=dict(url=self.url,run=run,title="2 bedroom villa in Seseh",
                     monthly_idr=20_000_000,published_on=self.today.isoformat())
        for _ in range(2):app.bridge_call("listing",listing)
        self.assertEqual(progress()["counts"]["match"],1)
        second=self.url.replace("100","201")
        app.bridge_call("reserve-listing",dict(run=run,url=second))
        app.bridge_call("source-result",dict(src,run=run,error="Ошибка страницы",items=[]))
        self.assertEqual(progress()["checked"],2)
        self.assertEqual(progress()["counts"]["failed"],1)
        app.action("work","stop-run",{})
        self.assertEqual((progress()["phase"],progress()["checked"]),("stopped",2))
        app.action("work","start-run",{})
        with self.assertRaises(ValueError):app.bridge_call("listing",listing)
        self.assertEqual(progress()["checked"],0)

    def test_completed_empty_search_stays_complete(self):
        app=self.app
        app.action("work","start-run",{})
        run=app.bridge_call("refresh-plan",{"version":2})["run"]
        for _ in range(2):
            src=app.bridge_call("source-plan",{"run":run})
            app.bridge_call("source-result",dict(src,run=run,items=[]))
        self.assertEqual(app.state("work")["search_progress"]["phase"],"complete")
        with app.db("work") as db:db.execute("UPDATE sources SET last=''")
        self.assertEqual(app.bridge_call("source-plan",{"run":run}),{})

    def test_limit_ends_once_and_stale_start_cannot_restart_again(self):
        a=self.app
        a.action("work","start-run",{})
        run=a.state("work")["run_id"]
        for i in range(15):
            url=f"https://www.facebook.com/marketplace/item/{i}/"
            self.assertTrue(a.bridge_call("reserve-listing",dict(run=run,url=url))["open"])
            a.bridge_call("listing",dict(run=run,url=url,title="Seseh 1 BR",published_on=self.today.isoformat()))
        self.assertTrue(a.state("work")["search_progress"]["finished"])
        self.assertFalse(a.bridge_call("reserve-listing",dict(run=run,url=self.url))["open"])
        a.action("work","start-run",{"previous":run})
        second=a.state("work")["run_id"]
        self.assertNotEqual(second,run)
        a.action("work","start-run",{"previous":run})
        self.assertEqual(a.state("work")["run_id"],second)
        self.assertFalse(any(v["current_search"] for v in a.state("work")["villas"]))

    def test_old_messages_stay_out_after_refresh(self):
        from core import ingest,put
        with self.app.db("work") as db:
            put(db,"fresh_search_from","2026-12-09T17:30:47+08:00")
            msg=dict(channel="messenger",thread=self.url,direction="in",body="Another villa for rent, 2 BR")
            for history in (False,True):
                self.assertIsNone(ingest(db,dict(msg,stamp="2026-12-09T09:30:46Z"),history=history))
            self.assertTrue(ingest(db,dict(msg,stamp="2026-12-09T09:31:00Z"),history=True))
            self.assertEqual(db.execute("SELECT count(*) FROM messages").fetchone()[0],1)
            self.assertEqual(db.execute("SELECT count(*) FROM villas").fetchone()[0],0)

    def test_queued_search_survives_busy_chat_and_unacknowledged_dispatch_expires(self):
        from core import put
        from search_progress import expire_start
        self.app.action("work","start-run",{})
        with self.app.db("work") as db:
            put(db,"search_dispatch","queued")
            put(db,"dispatch_at","2026-12-09T17:30:47+08:00")
            later=datetime.fromisoformat("2026-12-09T17:34:00+08:00")
            expire_start(db,later)
            self.assertFalse(setting(db,"progress_end"))
            put(db,"search_dispatch","sending")
            expire_start(db,later)
        state=self.app.state("work")["search_progress"]
        self.assertTrue(state["finished"])
        self.assertEqual(state["phase"],"dispatch_error")

    def test_old_photo_slots_survive_upgrade(self):
        import sqlite3
        from core import connect
        path=Path(self.temp.name)/"old.sqlite"
        db=sqlite3.connect(path)
        db.execute("CREATE TABLE villa_photos(villa TEXT,slot INTEGER CHECK(slot IN (1,2)),identity TEXT,url TEXT,mime TEXT,bytes BLOB,source TEXT,PRIMARY KEY(villa,slot))")
        db.execute("INSERT INTO villa_photos(villa,slot,bytes) VALUES('old',1,X'CAFE')")
        db.commit();db.close()
        db=connect(path)
        try:
            self.assertEqual(db.execute("SELECT bytes FROM villa_photos").fetchone()[0],b"\xca\xfe")
            db.execute("INSERT INTO villa_photos(villa,slot) VALUES('old',7)")
        finally:db.close()
