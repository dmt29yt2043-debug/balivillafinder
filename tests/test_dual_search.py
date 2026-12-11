import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path
import sys
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from app import App
from core import BALI,put,setting,proposal,ingest
from direct_search import execute
from run_control import set_running
from search_profile import first_message


class DualSearch(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.app=App(tmp.name)
        with self.app.db('work') as db:
            put(db,'search_chat','test')
            set_running(db,True)
            self.run_id=setting(db,'run_id')
            for area in ['Seseh','Pererenan']:
                db.execute("insert into sources(url,title) values(?,?)",('https://www.facebook.com/marketplace/search/?query=villa+'+area+'&daysSinceListed=7','Marketplace · '+area))
        day=datetime.now(BALI).date().isoformat()
        self.item=dict(listing='https://hithouse.app/listing/?id=12345678-1234-1234-1234-123456789abc',
            url='https://www.facebook.com/groups/villas/posts/7654321/',area='Seseh',title='Villa',beds='2',
            monthly_idr=20000000,feed_day=day,published_on=day)

    def call(self,action,value='',item=None):
        return execute(self.app,self.run_id,action,value,item)

    def test_fixed_publication_floor_applies_before_saving_from_either_source(self):
        for number,(feed,posted,hit_result) in enumerate([
            ("2026-12-09","2026-12-01","old"),("2026-12-01","2026-12-01","old"),
            ("2026-12-09",None,"unknown_date"),("2026-12-02","2026-12-02","added")
        ],1):
            item=dict(self.item,feed_day=feed,published_on=posted)
            self.assertEqual(self.call("hit-import",item={"items":[item]})["results"],[hit_result])
            self.assertTrue(self.call("reserve",str(number))["open"])
            market=dict(item,url=f"https://www.facebook.com/marketplace/item/{number}/",source_area="Seseh")
            self.call("save",item=market)
        state=self.app.state("work")
        self.assertEqual(len(state["villas"]),2)
        self.assertEqual([c["published"] for c in state["search_cards"]],["2026-12-02"]*2)
        from search_profile import publication_allowed
        from datetime import date
        self.assertTrue(publication_allowed({"published_on":"2026-12-02"},date(2026,12,17)))
        self.assertNotIn("daysSinceListed",self.call("source","Pererenan")["source_url"])

    def test_both_sources_finish_and_stop_blocks_late_writes(self):
        inspected={'terms':['monthly','yearly']}
        for area in ['Seseh','Pererenan']:self.call('finish',area,inspected)
        self.assertTrue(self.call('status')['active'])
        for expected in ['added','known']:
            data=self.call('hit-import',item={'items':[self.item],'scanned':23})
            self.assertEqual(data['results'],[expected])
        self.assertEqual(self.call('finish','HitHouse',inspected)['phase'],'complete')
        self.assertFalse(self.call('status')['active'])
        with self.assertRaises(ValueError):self.call('hit-import',item={'items':[self.item]})

    def test_button_routes_both_contracts_from_both_sources(self):
        self.app.action("work","stop-run",{})
        with patch("app.threading.Thread") as worker:
            self.app.action("work","start-run",{})
            worker.return_value.start.assert_called_once()
            self.run_id=worker.call_args.kwargs["args"][1]
        terms=["monthly","yearly"]
        annual="Minimum term: 1 year. IDR 25 million per month, paid monthly."
        mixed="Monthly: IDR 37,000,000 or yearly: IDR 330,000,000."
        for area in ("HitHouse","Seseh","Pererenan"):
            self.assertEqual(list(self.call("source",area)["search_terms"]),terms)
            with self.assertRaises(ValueError):
                self.call("finish",area,{"terms":["monthly"]})
        for number,(label,description) in enumerate([("Yearly",annual),("Monthly",mixed)],1):
            common=dict(self.item,title=label,monthly_idr=None,author_description=description)
            hit=dict(common,listing=self.item["listing"][:-1]+str(number),url=self.item["url"].replace("7654321",str(number)))
            self.assertEqual(self.call("hit-import",item={"items":[hit]})["results"],["added"])
            self.assertTrue(self.call("reserve",str(number))["open"])
            market=dict(common,url=f"https://www.facebook.com/marketplace/item/{number}/",source_area="Seseh")
            self.call("save",item=market)
        state=self.app.state("work")
        cards={c["villa"]:c for c in state["search_cards"]}
        self.assertEqual(len(cards),4)
        for v in state["villas"]:
            card=cards[v["id"]]
            self.assertEqual((card["review"],card["monthly_idr"]),("yearly",None) if v["title"]=="Yearly" else ("new",37000000))
        self.assertFalse(state["drafts"])
        for source in ("HitHouse","Seseh","Pererenan"):
            result=self.call("finish",source,{"terms":terms})
        self.assertEqual(result["phase"],"complete")

    def test_monthly_offer_from_second_hit_feed(self):
        annual=dict(self.item,lease_term="yearly",monthly_idr=None,author_description="Yearly only. IDR 250 million per year.")
        short=dict(self.item,listing=self.item["listing"][:-1]+"d",url=self.item["url"].replace("7654321","7654322"),
                   same_as=annual["url"],lease_term="monthly",author_description="Monthly or yearly rent.")
        for records,expected in [([annual],["added"]),([short],["linked"]),([annual],["known"])]:
            self.assertEqual(self.call("hit-import",item={"items":records})["results"],expected)
        cards=self.app.state("work")["search_cards"]
        self.assertEqual([(c["review"],c["monthly_idr"],c["source_link"]) for c in cards],[("new",20000000,short["listing"])])

    def test_rejection_and_availability_are_independent(self):
        self.call("hit-import",item={"items":[self.item]})
        with self.app.db("work") as db:
            vid=db.execute("SELECT villa FROM search_cards").fetchone()[0]
        self.app.action("work","search-review",dict(villa=vid,choice="rejected"))
        state=self.app.state("work")
        self.assertEqual((state["search_cards"][0]["review"],state["villas"][0]["available"]),("rejected","unknown"))
        with self.app.db("work") as db:
            db.execute("UPDATE villas SET available='available' WHERE id=?",(vid,))
            db.execute("UPDATE search_cards SET review='contacted' WHERE villa=?",(vid,))
        self.app.action("work","search-review",dict(villa=vid,choice="rejected"))
        state=self.app.state("work")
        self.assertEqual((state["search_cards"][0]["review"],state["villas"][0]["available"]),("rejected","available"))
        self.app.action("work","stop-run",{})
        self.app.action("work","search-review",dict(villa=vid,choice="restore"))
        state=self.app.state("work")
        self.assertEqual((state["search_cards"][0]["review"],state["villas"][0]["available"],state["villas"][0]["closed"]),("new","available",0))
        self.assertFalse(state["drafts"])

    def test_restore_preserves_queue_and_does_not_revive_other_closures(self):
        self.call("hit-import",item={"items":[self.item]})
        with self.app.db("work") as db:
            vid=db.execute("SELECT villa FROM search_cards").fetchone()[0]
            db.execute("UPDATE villas SET available='unavailable',closed=1 WHERE id=?",(vid,))
        for term,reason,expected in [("yearly","Уточнить точку","yearly"),("","Уточнить точку","verify"),("","","new")]:
            with self.app.db("work") as db:
                db.execute("UPDATE search_cards SET review='rejected',lease_term=?,reason=? WHERE villa=?",(term,reason,vid))
            for _ in range(2):
                self.assertEqual(self.app.action("work","search-review",dict(villa=vid,choice="restore")),{"review":expected})
            state=self.app.state("work")
            self.assertEqual((state["villas"][0]["available"],state["villas"][0]["closed"]),("unavailable",1))
            self.assertFalse(state["drafts"])

    def test_shared_facebook_limit_does_not_limit_feed(self):
        for i in range(5):
            url=self.item['url'].replace('7654321',str(7654321+i))
            self.assertTrue(self.call('original',url)['open'])
            self.assertFalse(self.call('original',url.replace('/posts/','/permalink/'))['open'])
        for i in range(10):self.assertTrue(self.call('reserve',str(101+i))['open'])
        self.assertFalse(self.call('reserve','301')['open'])
        self.assertFalse(self.app.bridge_call('reserve-listing',dict(run=self.run_id,url="https://www.facebook.com/marketplace/item/301/"))['open'])
        self.assertFalse(self.call('original',self.item['url'])['open'])
        self.assertEqual(self.call('hit-import',item={'items':[self.item]})['results'],['added'])
        self.app.action('work','stop-run',{})
        with self.assertRaises(ValueError):self.call('original',self.item['url'])

    def test_service_pause_and_first_contacts_apply_across_runs(self):
        from service_limits import restrict,restriction
        from outreach import wait_reason,prior_inquiry
        from core import now
        with self.app.db('work') as db:
            restrict(db,'messenger','Account verification required')
            for i in range(5):
                key=str(i)
                db.execute("INSERT INTO drafts(id,channel,thread,villa,state,stamp) VALUES(?,'whatsapp',?,?,'sent',?)",(key,key,key,now()))
                db.execute("INSERT INTO manual_replies(id,expires) VALUES(?,?)",(key,now()))
                db.execute("INSERT INTO browser_outreach VALUES(?,'old-run',1)",(key,))
            self.assertEqual(wait_reason(db,'telegram'),('',''))
            self.assertFalse(restriction(db,'telegram'))
        self.assertFalse(self.call('source','Seseh')['open'])
        self.assertFalse(self.call('reserve','555')['open'])
        self.assertTrue(self.call('source','HitHouse')['source_url'])
        with self.app.db('work') as db:
            set_running(db,False)
            set_running(db,True)
            self.assertIn('Account verification',restriction(db,'messenger'))
            self.assertTrue(prior_inquiry(db,'new','0'))

    def test_scheduled_refresh_skips_closed_threads_but_manual_checks_them(self):
        from browser_inbox import make_plan
        from core import bind,now
        import json
        self.call('hit-import',item={'items':[self.item]})
        thread='6280000000001'
        with self.app.db('work') as db:
            vid=db.execute("select id from villas").fetchone()[0]
            bind(db,'whatsapp',thread,vid)
            ingest(db,dict(channel='whatsapp',thread=thread,villa=vid,stamp=now(),direction='out',body='Hello'),history=True)
            db.execute("update villas set closed=1")
            for job,scheduled,expected in [('auto',True,False),('manual',False,True)]:
                db.execute("insert into chat_refresh(id,started) values(?,?)",(job,now()))
                make_plan(db,self.run_id,job,scheduled)
                targets=db.execute("select targets from browser_inbox_plan where job=? and channel='whatsapp'",(job,)).fetchone()[0]
                self.assertEqual(thread in json.loads(targets),expected)

    def test_open_card_syncs_archive_and_keeps_failed_reply_separate_from_inquiry(self):
        from core import bind,now
        from inbox import queue_reply
        self.call('hit-import',item={'items':[self.item]})
        phone='6280000000021'
        with self.app.db('work') as db:
            vid=db.execute("select id from villas").fetchone()[0]
            bind(db,'whatsapp',phone,vid)
            db.execute("update search_cards set review='contacted'")
            first=queue_reply(db,vid,'whatsapp',phone,'Is it available?','first-inquiry')
            db.execute("insert into browser_outreach values(?,?,1)",(first,self.run_id))
            failed=queue_reply(db,vid,'whatsapp',phone,'thank you','failed-reply')
            db.execute("update drafts set state='sent' where id=?",(first,))
            db.execute("update drafts set state='failed' where id=?",(failed,))
        msg=dict(channel='whatsapp',thread=phone,stamp=now(),direction='in',body='There is little traffic.',external_id='wa:receipt')
        with patch('refresh.archive_read',return_value=({phone:[msg]},[])) as archive:
            for _ in range(2):
                result=self.app.action('work','villa-detail',{'villa':vid})
                self.assertEqual(result['messages'][-1]['body'],msg['body'])
                self.assertTrue(result['archive_checked'])
                self.assertFalse(result['inquiry_preview'])
                self.assertEqual(next(r for r in result['replies'] if r['id']==failed)['state'],'failed')
            self.assertEqual(archive.call_count,1)
            self.assertEqual(archive.call_args.args[0],[phone])

    def test_source_photo_belongs_to_this_property(self):
        bad=dict(self.item,photo_urls=['https://example.com/map.png'])
        with self.assertRaises(ValueError):self.call('hit-import',item={'items':[bad]})
        text=first_message(dict(title='Room',url='',area='Seseh'),True,None)
        for token in ['from now through December 17','six-month-old daughter','monthly rent','two full months','extend']:
            self.assertIn(token,text)
        self.assertNotIn('December 15',text)
        for term in ('','yearly','long'):
            room=dict(title='Room',url='',area='Seseh')
            self.assertIn('Would the three of us be welcome in this room?',first_message(room,True,None,term))
            self.assertNotIn('daughter',first_message(room,False,None,term))

    def test_confirmation_requires_receipt_and_is_idempotent(self):
        import inbox
        from delivery import report
        self.call('hit-import',item={'items':[self.item]})
        with self.app.db("work") as db:
            vid=db.execute("select villa from search_cards").fetchone()[0]
            db.execute("update search_cards set review='contacted' where villa=?",(vid,))
            pid=proposal(db,vid,(datetime.now(BALI)+timedelta(days=1)).isoformat(),"-8.64,115.13",channel="messenger",thread=self.item['url'])
            result=inbox.confirm_viewing(db,pid)
            self.assertEqual(result['state'],'reserved')
            self.assertEqual(inbox.confirm_viewing(db,pid),{'state':'reserved'})
            db.execute("update drafts set state='inflight' where id=?",(result['id'],))
            report(db,'messenger',self.item['url'],result['id'],True)
            self.assertEqual(db.execute("select state from proposals where id=?",(pid,)).fetchone()[0],'confirmed')

    def test_declines_substitute_only_once_in_actual_conversation(self):
        self.call('hit-import',item={'items':[self.item]})
        with self.app.db("work") as db:
            vid=db.execute("select villa from search_cards").fetchone()[0]
            db.execute("update search_cards set review='contacted'")
            msg=dict(channel='messenger',thread=self.item['url'],villa=vid,direction='in',stamp=datetime.now(BALI).isoformat(),body='That house is already rented, I have another villa.')
            ingest(db,dict(msg,external_id='a'))
            self.assertEqual(db.execute("select purpose,state from drafts").fetchone()[:],('Отказ от замены','armed'))
            ingest(db,dict(msg,external_id='a'))
            self.assertEqual(db.execute("select count(*) from drafts").fetchone()[0],1)

    def test_rented_reply_updates_the_right_villa_in_a_shared_chat(self):
        from core import RENTED_STATUS, add_villa, bind, confirms_rented
        self.call("hit-import",item={"items":[self.item]})
        with self.app.db("work") as db:
            vid=db.execute("select villa from search_cards").fetchone()[0]
            db.execute("update search_cards set review='contacted' where villa=?",(vid,))
            other=add_villa(db,dict(title="Other property"))
            thread="6281234567890"
            for villa in (vid,other):bind(db,"whatsapp",thread,villa)
            first=datetime.now(BALI).replace(microsecond=0)
            ingest(db,dict(channel="whatsapp",thread=thread,villa=vid,direction="out",stamp=first.isoformat(),body=self.item["url"]),history=True)
            stamp=(first+timedelta(seconds=3)).isoformat()
            for text in ("Is it already rented?", "It is not yet rented out", "Rented until 15 December 2026", "The other villa is already rented"):
                self.assertFalse(confirms_rented(text,stamp,"2026-12-17"))
            key=ingest(db,dict(channel="whatsapp",thread=thread,direction="in",stamp=stamp,body="Hi, just rented today 6month 🙏"))
            self.assertEqual(db.execute("select villa from messages where id=?",(key,)).fetchone()[0],vid)
            self.assertEqual(db.execute("select available,next_step,closed from villas where id=?",(vid,)).fetchone()[:],("unavailable",RENTED_STATUS,1))
            self.assertEqual(db.execute("select review from search_cards where villa=?",(vid,)).fetchone()[0],"rejected")
            self.assertEqual(db.execute("select available from villas where id=?",(other,)).fetchone()[0],"unknown")
            self.assertFalse(db.execute("select 1 from drafts").fetchone())

    def test_telegram_only_personal_contact_and_reply_stay_in_same_thread(self):
        import browser_inbox, outreach
        from core import now
        personal="https://t.me/owner_test"
        self.call("hit-import",item={"items":[dict(self.item,seller_telegram=personal)]})
        vid=self.app.state("work")["villas"][0]["id"]
        with patch("outreach.threading.Thread"):
            key=self.app.action("work","search-review",dict(villa=vid,choice="contact"))["id"]
        with self.app.db("work") as db:
            self.assertEqual(outreach.selected(db,self.run_id,key)["channel"],"telegram")
            with self.assertRaises(ValueError):outreach.execute(db,self.run_id,key,"claim","telegram","https://t.me/HitHouseApp")
        with self.app.db("work") as db:
            self.assertTrue(outreach.execute(db,self.run_id,key,"claim","telegram",personal)["claimed"])
        with self.app.db("work") as db:
            outreach.execute(db,self.run_id,key,"sent")
            db.execute("INSERT INTO chat_refresh(id,started,claimed) VALUES(?,?,'browser')",("test",now()))
        with self.app.db("work") as db:
            self.assertEqual(browser_inbox.execute(db,self.run_id,"test","list")["channels"],{personal:"telegram"})
        with self.app.db("work") as db:
            browser_inbox.execute(db,self.run_id,"test","save",[dict(thread=personal,stamp=now(),body="Yes, available!")])
            self.assertEqual(db.execute("SELECT available FROM villas WHERE id=?",(vid,)).fetchone()[0],"available")

    def test_invitation_changes_rental_availability_and_later_pin_preserves_it(self):
        import inbox
        from core import now, confirms_viewing
        self.call("hit-import",item={"items":[self.item]})
        with self.app.db("work") as db:
            vid=db.execute("select villa from search_cards").fetchone()[0]
            db.execute("update search_cards set review='contacted' where villa=?",(vid,))
            msg=dict(channel="messenger",thread=self.item["url"],villa=vid,direction="in",stamp=now())
            ingest(db,dict(msg,body="Hi, there is no construction around the villa.\n\nWould you like to arrange a visit? 😊"))
            ingest(db,dict(msg,body="https://maps.app.goo.gl/test"))
            self.assertEqual(db.execute("select available,offer_review from villas where id=?",(vid,)).fetchone()[:],("available","pending"))
            self.assertEqual(inbox.detail(db,vid)["available"],"available")
            self.assertFalse(db.execute("select 1 from proposals").fetchone())
            for text in ["Would you like to visit another villa?", "It’s rented. Would you like to arrange a visit?", "Would you like to see photos?", "https://maps.app.goo.gl/test"]:
                self.assertFalse(confirms_viewing(text))
