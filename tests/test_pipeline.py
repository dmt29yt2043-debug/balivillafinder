import json
import sqlite3
import sys
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from app import App
from core import *
from inputs import SheetSync, whatsapp_export, save_source, store_results, due_sources, matches_source, ListingsPage
from native import unpack
from screenshots import parse_lines, save_review
from services import Google, Telegram, assess, coordinator_reply, decision, reconcile_calendar, route_point, windows
from delivery import enabled, lease, report
from chat_viewings import reconcile_whatsapp

CLOCK=datetime(2026,12,3,16,0,tzinfo=BALI)
TIME="2026-12-04T10:00+08:00"
PIN="https://maps.google.com/?q=-8.64,115.13"

class Calendar:
    def __init__(self):self.events={};self.blocked=[]
    def busy(self,a,b):return self.blocked
    def travel(self,a,b,t):return 15
    def existing(self,eid,pid):return eid in self.events
    def verify_slot(self,eid,start,end):return True
    def record(self,p,v):
        key="b"+p["id"];self.events[key]=p["id"];return key

class Pipeline(unittest.TestCase):
    def setUp(self):
        self.db=connect(":memory:")
        self.v=add_villa(self.db,{"title":"Test villa","phone":"+62 811-1111-1111","ref":"A101","pin":PIN})
        self.thread="6281111111111"
        self.i=0
        windows(self.db,"2026-12-04T09:00+08:00","2026-12-04T16:00+08:00","Home")
        self.db.execute("INSERT INTO travel VALUES('Home',?,15)",(PIN,))
    def tearDown(self):self.db.close()
    def villa(self,vid=None):return self.db.execute("SELECT * FROM villas WHERE id=?",(vid or self.v,)).fetchone()
    def msg(self,text,direction="in",key=None,stamp=None):
        self.i+=1
        return ingest(self.db,dict(channel="whatsapp",thread=self.thread,body=text,direction=direction,stamp=stamp or (CLOCK+timedelta(minutes=self.i)).isoformat(),external_id=key))
    def prop(self,vid=None,t=TIME,pin=PIN):return proposal(self.db,vid or self.v,t,pin)
    def test_source_from_plain_link_and_instructions(self):
        url=save_source(self.db,{"url":"facebook.com/groups/example","description":"Ищи 2–3 спальни до 40 млн в месяц"})
        src=due_sources(self.db)[0]
        items=[dict(title="2 bedroom villa in Seseh",url="https://www.facebook.com/marketplace/item/22/",price="IDR 39m/month"),
               dict(title="3 bedroom villa in Seseh",url="https://www.facebook.com/marketplace/item/33/",price="IDR 45m/month")]
        store_results(self.db,src,items);store_results(self.db,src,items)
        self.assertEqual(self.db.execute("SELECT count(*) FROM source_villas").fetchone()[0],1)
        self.assertFalse(matches_source(src["description"],dict(title="1 BR villa")))
        self.assertTrue(matches_source(src["description"],dict(title="Villa with garden")))
        self.assertTrue(matches_source(src["description"],dict(title="2 bedroom villa",price="IDR 300m/year")))
        save_source(self.db,{"url":url,"description":"3 спальни"})
        self.assertEqual(due_sources(self.db)[0]["description"],"3 спальни")
    def test_html_source_detail_and_collection(self):
        page=ListingsPage("https://example.com/rentals")
        page.feed('<h1>Rentals</h1><a href="/villa/sari">Villa Sari</a><a href="/about">About</a>')
        self.assertEqual([x["url"] for x in page.listings()],["https://example.com/villa/sari"])
        page=ListingsPage("https://example.com/villa/sari")
        page.feed('<meta property="og:title" content="Villa Sari"><meta name="description" content="2 BR">')
        self.assertEqual(page.listings()[0]["note"],"2 BR")
    def test_reviewed_screenshot_status_and_replay(self):
        def line(t,x,y):
            return dict(text=t,x=x,y=y,w=.21,h=.02)
        result=parse_lines([line("+62 811-1111-1111",.05,.01),line("Today",.5,.15),
                            line("Hi! 12:37",.55,.3),line("Sorry, rented out 12:47",.02,.45)])
        self.assertEqual(result["phone"],"+62 811-1111-1111")
        self.assertEqual([r["direction"] for r in result["messages"]],["out","in"])
        self.assertEqual(self.villa()["available"],"unknown")
        data=dict(villa=self.v,thread=result["phone"],messages=[dict(r,stamp="2026-12-03T"+r["time"]+"+08:00") for r in result["messages"]])
        self.assertEqual(save_review(self.db,data)["count"],2)
        self.assertEqual(self.villa()["available"],"unavailable")
        self.assertEqual(save_review(self.db,data)["duplicates"],2)

    def test_duplicates_receive_photos_without_drafts(self):
        item=dict(title="Beach villa",url="https://example.com/villa")
        vid=add_villa(self.db,item)
        before=self.db.execute("SELECT count(*) FROM drafts").fetchone()[0]
        urls=["https://example.com/"+str(i)+".jpg" for i in range(14)]
        self.assertEqual(vid,add_villa(self.db,dict(item,photos=urls),True))
        self.assertEqual([r[0] for r in self.db.execute("SELECT url FROM villa_photos WHERE villa=? ORDER BY slot",(vid,))],urls[:12])
        self.assertEqual(before,self.db.execute("SELECT count(*) FROM drafts").fetchone()[0])

    def test_viewing_contact_from_actual_channel(self):
        self.msg("You can come tomorrow at 10:00")
        row=self.db.execute("SELECT channel,phone FROM visit_contacts").fetchone()
        self.assertEqual(tuple(row),("whatsapp",self.villa()["phone"]))
    def test_raden_keys(self):
        self.msg("The villa is currently available");self.msg("Let me check with the owner for the keys")
        self.assertEqual(self.villa()["available"],"available");self.assertEqual(self.villa()["visit"],"waiting")
        self.assertEqual(self.db.execute("SELECT count(*) FROM proposals").fetchone()[0],0)
    def test_restu_decline_does_not_cancel_pri(self):
        pri=add_villa(self.db,{"title":"Pri","phone":"+62 811-2222-1111"})
        p1,p2=self.prop(),self.prop(pri)
        self.msg("We have decided to pass on this viewing","out")
        self.assertEqual(self.db.execute("SELECT state FROM proposals WHERE id=?",(p1,)).fetchone()[0],"revoked")
        self.assertEqual(self.db.execute("SELECT state FROM proposals WHERE id=?",(p2,)).fetchone()[0],"offered")
    def test_orchid_open_time(self):
        other=add_villa(self.db,{"title":"Villa Orchid","phone":self.thread,"ref":"MC140"})
        self.msg("MC140 viewing tomorrow after 2 pm")
        self.assertEqual(self.villa(other)["visit"],"waiting");self.assertEqual(self.villa()["visit"],"none")
    def test_ambiguous_and_quoted(self):
        add_villa(self.db,{"title":"Second","phone":self.thread,"ref":"B102"})
        self.msg("Rented")
        self.assertEqual(self.villa()["available"],"unknown")
        self.assertIsNone(self.db.execute("SELECT villa FROM messages").fetchone()[0])
        self.assertEqual(self.db.execute("SELECT purpose FROM drafts").fetchone()[0],"Уточнить объект")
        ingest(self.db,dict(channel="whatsapp",thread=self.thread,body="Rented",quote="A101",direction="in",stamp=(CLOCK+timedelta(hours=2)).isoformat()))
        self.assertEqual(self.villa()["available"],"unavailable")
    def test_replay_and_edits(self):
        self.msg("You can come tomorrow at 10:00",key="1")
        self.msg("You can come tomorrow at 10:00",key="1")
        self.msg("You can come tomorrow at 12:00",key="1")
        self.assertEqual(self.db.execute("SELECT count(*) FROM messages").fetchone()[0],1)
        self.assertEqual(self.db.execute("SELECT count(*) FROM proposals WHERE state='offered'").fetchone()[0],1)
        self.assertIn("12:00",self.db.execute("SELECT start FROM proposals WHERE state='offered'").fetchone()[0])
    def test_old_reply_does_not_overwrite(self):
        self.msg("Sorry, rented out")
        self.msg("Currently available",stamp=CLOCK.isoformat())
        self.assertEqual(self.villa()["available"],"unavailable")
    def test_earliest_date(self):
        self.msg("Available from December 16");self.assertEqual(self.villa()["closed"],1)
    def test_temporary_is_not_rented(self):
        self.msg("Not available now but available from December 11")
        self.assertFalse(self.villa()["closed"])
    def test_two_months_and_source(self):
        self.msg("How many months?");row=self.db.execute("SELECT * FROM drafts").fetchone()
        self.assertIn("two months",row["body"]);self.assertEqual(row["state"],"draft");self.assertEqual(row["thread"],self.thread)
    def test_new_option(self):
        self.msg("Another villa instead: https://www.facebook.com/marketplace/item/111/")
        self.assertEqual(self.db.execute("SELECT count(*) FROM villas WHERE alternative=1").fetchone()[0],1)
        self.assertFalse(self.villa()["closed"])
    def test_selected_four_and_yearly(self):
        for title,beds,picked,closed in [("Yearly only villa",2,True,1),("Villa one",4,False,1),("Villa two",4,True,0)]:
            vid=add_villa(self.db,dict(title=title,beds=beds,picked=picked,area="Pererenan"),True)
            self.assertEqual(self.villa(vid)["closed"],closed)
    def test_route_and_buffers(self):
        pid=self.prop();p=self.db.execute("SELECT * FROM proposals WHERE id=?",(pid,)).fetchone()
        self.assertEqual(assess(self.db,p,clock=CLOCK),(15,0))
        self.db.execute("UPDATE travel SET minutes=55")
        with self.assertRaises(ValueError):assess(self.db,p,clock=CLOCK)
    def test_route_to_next(self):
        other=add_villa(self.db,dict(title="Second"))
        later=self.prop(other,"2026-12-04T10:35+08:00","B")
        self.db.execute("UPDATE proposals SET state='reserved' WHERE id=?",(later,))
        self.db.execute("INSERT INTO travel VALUES(?, 'B', 10)",(PIN,))
        p=self.prop()
        with self.assertRaises(ValueError):decision(self.db,p,"approve",clock=CLOCK)
    def test_conflict_and_stale_button(self):
        p=self.prop();g=Calendar();g.blocked=[(CLOCK+timedelta(hours=18),CLOCK+timedelta(hours=19))]
        with self.assertRaises(ValueError):decision(self.db,p,"approve",g,CLOCK)
        newer=self.prop(t="2026-12-04T11:00+08:00")
        self.assertEqual(decision(self.db,p,"approve",g,CLOCK),"revoked")
        self.assertNotEqual(p,newer)
    def test_remote_event_recovery_and_duplicate(self):
        p=self.prop();g=Calendar()
        self.assertEqual(decision(self.db,p,"approve",g,CLOCK),"calendar_pending")
        g.events["b"+p]=p  # response lost after remote insert
        reconcile_calendar(self.db,g,CLOCK);reconcile_calendar(self.db,g,CLOCK)
        self.assertEqual(decision(self.db,p,"approve",g,CLOCK),"recorded")
        self.assertEqual(len(g.events),1)
        self.assertEqual(self.db.execute("SELECT count(*) FROM drafts WHERE purpose='Подтверждение'").fetchone()[0],1)

    def test_whatsapp_refresh_recovers_owner_agreement_after_pending(self):
        self.msg("Can we visit tomorrow?", "out")
        self.msg("What time tomorrow?")
        self.msg("Can we do at 9.15?", "out")
        self.msg("9:15 tomorrow works for you. I'll pass that time to the owner for confirmation.")
        reconcile_whatsapp(self.db, clock=CLOCK)
        self.assertIsNone(self.db.execute("SELECT id FROM proposals WHERE state='confirmed'").fetchone())
        self.msg("The owner has confirmed the villa can be viewed Friday 4 December at 09:15 am.")
        reconcile_whatsapp(self.db, clock=CLOCK)
        reconcile_whatsapp(self.db, clock=CLOCK)
        p = self.db.execute("SELECT * FROM proposals WHERE state='confirmed'").fetchall()
        self.assertEqual([r["start"] for r in p], ["2026-12-04T09:15+08:00"])
        self.assertEqual(self.villa()["visit"], "confirmed")
        g = Calendar()
        reconcile_calendar(self.db, g, CLOCK)
        reconcile_calendar(self.db, g, CLOCK)
        self.assertEqual(list(g.events), ["b"+p[0]["id"]])
        self.assertEqual(self.db.execute("SELECT count(*) FROM drafts WHERE purpose='Подтверждение'").fetchone()[0], 0)

    def test_chat_confirmation_after_introductions_and_later_cancellation(self):
        self.msg("Can we schedule a viewing tomorrow?", "out")
        self.msg("We can arrange the visit anytime after 11am")
        self.msg("lets schedule at 11? tommorow", "out")
        self.msg("What is your name?")
        self.msg("Maxim. And you?", "out")
        self.msg("Indah. OK Maxim, see you tommorow at 11am")
        reconcile_whatsapp(self.db, self.thread, CLOCK)
        self.assertEqual(self.db.execute("SELECT start FROM proposals WHERE state='confirmed'").fetchone()[0], "2026-12-04T11:00+08:00")
        self.msg("The viewing is cancelled.")
        reconcile_whatsapp(self.db, self.thread, CLOCK)
        self.assertIsNone(self.db.execute("SELECT id FROM proposals WHERE state='confirmed'").fetchone())

    def test_open_ended_viewing_and_unrelated_agreement(self):
        self.msg("Could we come by for a viewing tomorrow after 11?", "out")
        self.msg("Yes see you")
        self.msg("Can we check in tomorrow at 4 pm?", "out")
        self.msg("Confirmed.")
        reconcile_whatsapp(self.db, clock=CLOCK)
        self.assertIsNone(self.db.execute("SELECT id FROM proposals WHERE state='confirmed'").fetchone())

    def test_confirm_arrival_window_from_same_chat_without_duplicate_event(self):
        start,end="2026-12-04T13:00+08:00","2026-12-04T13:30+08:00"
        pid=proposal(self.db,self.v,start,PIN,channel="whatsapp",thread=self.thread)
        self.db.execute("UPDATE proposals SET state='reserved',pin='' WHERE id=?",(pid,))
        self.db.execute("INSERT INTO visit_arrival_windows VALUES(?,?)",(pid,end))
        self.msg("You can come tomorrow for viewing around 11-3pm")
        self.msg("I will come tommorow at 1-1.30. please send the confirmation and exact link","out")
        self.msg("Noted sir🙏🏻")
        self.msg(PIN)
        reconcile_whatsapp(self.db,self.thread,CLOCK)
        self.assertEqual(self.db.execute("SELECT state FROM proposals WHERE id=?",(pid,)).fetchone()[0],"reserved")
        self.msg("Mr. Andre will meet you tomorrow and accompany you during the villa viewing🙏🏻")
        for _ in range(2):
            reconcile_whatsapp(self.db,self.thread,CLOCK)
        rows=self.db.execute("""SELECT p.id,p.state,p.pin,p.start,w.end FROM proposals p
            LEFT JOIN visit_arrival_windows w ON w.proposal=p.id""").fetchall()
        self.assertEqual([tuple(r) for r in rows],[(pid,"confirmed",PIN,start,end)])
        self.assertEqual(self.db.execute("SELECT start FROM agreed_viewing_times WHERE villa=?",(self.v,)).fetchone()[0],start)
        self.msg("The viewing is cancelled.")
        reconcile_whatsapp(self.db,self.thread,CLOCK)
        self.assertIsNone(self.db.execute("SELECT villa FROM agreed_viewing_times").fetchone())

    def test_agreed_time_from_personal_chats_moves_card_only_after_acceptance(self):
        from inbox import villa_status
        for channel,thread in [('telegram','https://t.me/listing_author'),('messenger','https://www.facebook.com/messages/t/321/')]:
            vid=add_villa(self.db,{'title':channel,'url':thread})
            bind(self.db,channel,thread,vid)
            def turn(direction,body,minute):
                ingest(self.db,dict(channel=channel,thread=thread,villa=vid,direction=direction,
                    stamp=f'2099-01-05T10:{minute:02}+08:00',body=body),history=True)
            turn('out','Можем приехать на просмотр завтра в 11:30?',0)
            self.assertIsNone(villa_status(self.db,vid)['agreed_start'])
            turn('in','Да, договорились!',1)
            self.assertEqual(villa_status(self.db,vid)['agreed_start'],'2099-01-06T11:30+08:00')
            turn('in','Просмотр отменён.',2)
            self.assertIsNone(villa_status(self.db,vid)['agreed_start'])
    def test_double_booking(self):
        p=self.prop();decision(self.db,p,"approve",clock=CLOCK)
        other=add_villa(self.db,dict(title="Second"))
        with self.assertRaises(ValueError):decision(self.db,self.prop(other),"approve",clock=CLOCK)
    def test_missing_road_is_not_zero(self):
        self.db.execute("DELETE FROM travel")
        with self.assertRaisesRegex(ValueError,"время пути"):decision(self.db,self.prop(),"approve",clock=CLOCK)
    def test_import_export_again(self):
        text="[03/12/2026, 12:10] Max: Would this work?\n[03/12/2026, 12:11] Dewa: Sorry, rented out"
        for _ in range(2):self.assertEqual(whatsapp_export(self.db,text,self.thread,"Max"),2)
        self.assertEqual(self.db.execute("SELECT count(*) FROM messages").fetchone()[0],2)
        self.assertEqual(self.villa()["closed"],1)
    def test_native_date_required(self):
        self.assertIsNone(unpack("Your message: rented",self.thread,CLOCK))
        self.assertEqual(unpack("Your message: hi, Today 14:15",self.thread,CLOCK)["direction"],"out")
    def test_demo_work_separate_and_no_external_sends(self):
        with tempfile.TemporaryDirectory() as root, patch("urllib.request.urlopen",side_effect=AssertionError("outbound")):
            app=App(root);app.tick()
            s=app.state("demo");app.action("demo","decision",{"id":s["proposals"][0]["id"],"action":"approve"})
            self.assertEqual(len(app.state("work")["villas"]),0)
            with self.assertRaises(ValueError):app.action("demo","pair",{})
            with self.assertRaises(ValueError):app.bridge_call("send",{})
    def test_no_calendar_invite(self):
        g=Google(Path("/tmp"),{"calendar_id":"test"});p=self.db.execute("SELECT * FROM proposals WHERE id=?",(self.prop(),)).fetchone()
        with patch.object(g,"api",return_value={}) as api:g.record(p,self.villa())
        endpoint,method,data=api.call_args.args
        self.assertIn("sendUpdates=none",endpoint);self.assertNotIn("attendees",data)
    def test_telegram_owner(self):
        tg=Telegram({"telegram_token":"0:test","telegram_chat":"99"})
        update={"update_id":3,"message":{"text":"/pause","chat":{"id":99,"type":"private"},"from":{"id":12}}}
        with patch.object(tg,"call",return_value=[update]) as request:
            tg.poll(self.db);self.assertEqual(request.call_count,1)
        self.assertNotEqual(setting(self.db,"paused"),"1")
    def test_no_reopen_after_sold(self):
        self.msg("Rented")
        self.msg("Currently available now")
        self.assertTrue(self.villa()["closed"])
    def test_realtor_transport_locked_by_default(self):
        self.msg("How many months?")
        self.assertFalse(enabled(self.db))
        self.assertEqual(lease(self.db,"whatsapp",self.thread),{})
        self.db.execute("UPDATE drafts SET state='armed'")
        self.assertEqual(lease(self.db,"whatsapp",self.thread),{})
    def test_lease_once_and_uncertain_blocks_retry(self):
        self.msg("How many months?")
        self.db.execute("UPDATE drafts SET state='armed'")
        put(self.db,"delivery_until",(datetime.now(BALI)+timedelta(minutes=1)).isoformat())
        self.assertFalse(lease(self.db,"whatsapp","different"))
        one=lease(self.db,"whatsapp",self.thread);self.assertTrue(one["id"])
        self.assertEqual(lease(self.db,"whatsapp",self.thread),{})
        report(self.db,"whatsapp",self.thread,one["id"],False)
        self.assertEqual(self.db.execute("SELECT state FROM drafts").fetchone()[0],"uncertain")
        self.assertFalse(lease(self.db,"whatsapp",self.thread))
    def test_natural_calendar_windows(self):
        msg=coordinator_reply(self.db,"Завтра с 10 до 12 и с 13 до 16, выезжаю из Переренана на байке",CLOCK)
        self.assertIn("окон: 2",msg)
        self.assertEqual(setting(self.db,"transport"),"TWO_WHEELER")
        self.assertEqual(self.db.execute("SELECT count(*) FROM windows WHERE origin='Переренана'").fetchone()[0],2)
    def test_map_from_chat(self):
        self.assertEqual(route_point(PIN)["location"]["latLng"],{"latitude":-8.64,"longitude":115.13})
    def test_postinsert_conflict(self):
        from unittest.mock import Mock
        g=Calendar();g.verify_slot=lambda *args:False;g.event_url=lambda:"local-test";g.api=Mock()
        pid=self.prop();decision(self.db,pid,"approve",g,CLOCK);reconcile_calendar(self.db,g,CLOCK)
        self.assertEqual(self.db.execute("SELECT state FROM proposals").fetchone()[0],"conflict")
        self.assertEqual(g.api.call_args.args[1],"DELETE")
        self.assertEqual(self.db.execute("SELECT count(*) FROM drafts WHERE purpose='Подтверждение'").fetchone()[0],0)
    def test_default_live_db_no_demo_or_grant(self):
        with tempfile.TemporaryDirectory() as tmp:
            app=App(tmp); app.action("demo","reset-demo",{})
            row=app.state("work");self.assertFalse(row["delivery"]);self.assertEqual(row["villas"],[])
            with self.assertRaises(ValueError):app.action("work","reset-demo",{})
    def test_sheet_stable_ids_after_sort(self):
        rows=[["Ссылка","Спальни"],["https://www.facebook.com/marketplace/item/123/?tracking=abc","2","50","Villa A"],["https://www.facebook.com/marketplace/item/456/","2","40","Villa B"]]
        self.assertEqual(import_sheet(self.db,rows),2)
        self.assertEqual(import_sheet(self.db,[rows[0],rows[2],rows[1]]),0)
        self.assertEqual(self.db.execute("SELECT sheetrow FROM villas WHERE title='Villa A'").fetchone()[0],3)
    def test_export_timezone(self):
        whatsapp_export(self.db,"[03/12/2026, 12:10] Max: Hello",self.thread,"Max",True,"+03:00")
        self.assertIn("17:10",self.db.execute("SELECT stamp FROM messages").fetchone()[0])

if __name__=="__main__":unittest.main()

