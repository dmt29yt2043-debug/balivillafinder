import sys
import tempfile
import unittest
import base64
import io
import json
from unittest.mock import patch
from PIL import Image
from pathlib import Path
from datetime import datetime, timedelta

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from app import App
from core import add_villa, bind, ingest, BALI, uid
from inbox import inquiry_statuses, queue_reply
from photo_matches import duplicate_cards, matches
from reply_suggestions import conversation

class GalleryReplies(unittest.TestCase):
    def test_video_cover_is_a_single_fallback_and_original_photo_replaces_it(self):
        from gallery import photo_index,photo_preview,save_photos,video_cover
        img=Image.effect_noise((1240,960),50).convert("RGB")
        out=io.BytesIO()
        img.save(out,"JPEG",quality=85)
        source="https://www.facebook.com/marketplace/item/191/"
        frame=video_cover(base64.b64encode(out.getvalue()).decode(),source)
        with tempfile.TemporaryDirectory() as folder:
            app=App(folder)
            with app.db("work") as db:
                vid=add_villa(db,dict(title="Video villa",url=source,photos=[frame,frame]))
                photos=photo_index(db,"work")[vid]
                self.assertEqual(len(photos),1)
                self.assertEqual((photos[0]["kind"],photos[0]["source"]),("video_frame",source))
                raw=db.execute("SELECT bytes FROM villa_photos WHERE villa=?",(vid,)).fetchone()[0]
                self.assertLessEqual(len(raw),400000)
                preview=photo_preview(raw,480)
                self.assertLess(len(preview),len(raw))
                self.assertEqual(Image.open(io.BytesIO(preview)).width,480)
                save_photos(db,vid,[{"url":"https://example.org/real.jpg"},frame])
                self.assertEqual(photo_index(db,"work")[vid][0]["url"],"https://example.org/real.jpg")
                self.assertEqual(len(photo_index(db,"work")[vid]),1)

    def test_notes_use_only_the_selected_thread_and_never_queue_a_send(self):
        with tempfile.TemporaryDirectory() as folder:
            app=App(folder)
            phone="62811234567"
            with app.db("work") as db:
                vid=add_villa(db,dict(title="My villa",phone=phone))
                def draft(body,state):
                    key=queue_reply(db,vid,"whatsapp",phone,body,uid("notes",body))
                    db.execute("UPDATE drafts SET state=? WHERE id=?",(state,key))
                draft("A confirmed question","sent")
                draft("An unsent text","queued")
            with patch("reply_suggestions.write_from_notes",return_value="Thank you!") as writer:
                args=dict(villa=vid,channel="whatsapp",thread=phone,notes="Поблагодари")
                self.assertEqual(app.action("work","compose-reply",args),{"body":"Thank you!"})
                ctx=json.loads(writer.call_args[0][0])
                self.assertEqual(ctx["conversation"],[{"speaker":"renter","text":"A confirmed question"}])
                with self.assertRaises(ValueError):app.action("work","compose-reply",dict(args,thread="other"))
                writer.assert_called_once()
            with app.db("work") as db:
                self.assertEqual(db.execute("SELECT count(*) FROM manual_replies").fetchone()[0],2)

    def test_send_notes_survives_reopen_and_repeated_submission(self):
        with tempfile.TemporaryDirectory() as folder:
            app=App(folder)
            with app.db("work") as db:
                from core import put
                put(db,"paused","0")
                vid=add_villa(db,dict(title="House",phone="62811234567"))
            data=dict(villa=vid,channel="whatsapp",thread="62811234567",notes="Спроси, тихо ли.",nonce="unique-note-request")
            job=app.action("work","send-notes",data)
            self.assertEqual(job,app.action("work","send-notes",data))
            restarted=App(folder)
            with patch("reply_suggestions.write_from_notes",return_value="Is it quiet?"),patch("sender.dispatch") as deliver:
                self.assertTrue(restarted.prepare_next_reply("work"))
                self.assertFalse(restarted.prepare_next_reply("work"))
                self.assertEqual(restarted.action("work","send-notes",data)["id"],job["id"])
                with restarted.db("work") as db:
                    rows=db.execute("SELECT body,thread,state FROM drafts WHERE villa=?",(vid,)).fetchall()
                    self.assertEqual([tuple(row) for row in rows],[("Is it quiet?","62811234567","armed")])
                deliver.assert_called_once()
            failed=dict(data,nonce="unique-note-failure")
            restarted.action("work","send-notes",failed)
            with patch("reply_suggestions.write_from_notes",side_effect=ValueError("Model unavailable")):
                restarted.prepare_next_reply("work")
            with restarted.db("work") as db:
                self.assertEqual(db.execute("SELECT state FROM note_replies WHERE nonce=?",(failed["nonce"],)).fetchone()[0],"failed")
                self.assertEqual(db.execute("SELECT count(*) FROM drafts WHERE villa=?",(vid,)).fetchone()[0],1)

    def test_copied_descriptions_are_flagged_across_sources(self):
        with tempfile.TemporaryDirectory() as folder:
            app=App(folder)
            text="Our two bedroom villa is available in Pererenan by the rice fields with a large enclosed living area and a private pool. Cleaning and drinking water are included."
            with app.db('work') as db:
                def listing(url,body):
                    return add_villa(db,dict(url=url,title='Villa',area='Pererenan',author_description=body))
                first=listing('https://t.me/RentalGroup/9',text)
                second=listing('https://www.facebook.com/marketplace/item/321/',text.upper().replace('.','!'))
                other=listing('https://t.me/RentalGroup/10','Private villa for rent')
            villas={v['id']:v for v in app.state('work')['villas']}
            self.assertEqual(villas[first]['description_matches'],[second])
            self.assertEqual(villas[second]['description_matches'],[first])
            self.assertEqual(villas[other]['description_matches'],[])
            self.assertIsNone(villas[second]['duplicate_of'])

    def test_two_distinct_matching_views_of_same_size_property(self):
        a,b='abcdef01987654320011223344556677','0011223344556677abcdef0198765432'
        rows=[('first',a,'Seseh','2',0),('first',b,'Seseh','2',0),
              ('same',a[:-1]+'6','Seseh','2',0),('same',b,'Seseh','2',0),
              ('one',a,'Seseh','2',0),('one',a,'Seseh','2',0),
              ('other',a,'Seseh','1',0),('other',b,'Seseh','1',0)]
        self.assertEqual(matches(tuple(rows)),[('first','same')])

    def test_possible_reposts_keep_their_own_cards_and_remember_viewed_listing(self):
        with tempfile.TemporaryDirectory() as folder:
            app=App(folder)
            a,b='abcdef01987654320011223344556677','0011223344556677abcdef0198765432'
            with app.db('work') as db:
                def listing(name,area,photos):
                    vid=add_villa(db,dict(title=name,agent=name,area=area,beds='2'))
                    db.execute("INSERT INTO search_cards(villa,review,shared) VALUES(?,'new',0)",(vid,))
                    db.executemany("INSERT INTO photo_signatures VALUES(?,?,?)",
                                   [(vid,i,p) for i,p in enumerate(photos)])
                    return vid
                first=listing('Agent A','Seseh',[a,b])
                seen=listing('Agent B','Seseh',[b,a])
                weak=listing('Agent C','Seseh',[a])
                nearby=listing('Agent D','Munggu',[a,b])
            app.action('work','villa-detail',dict(villa=seen,opened=True))
            with app.db('work') as db:
                hidden,candidates=duplicate_cards(db)
                self.assertEqual(hidden,{first:seen})
                self.assertEqual(candidates[seen],{first:2,weak:1,nearby:2})
                self.assertEqual(db.execute("SELECT villa FROM opened_listings").fetchone()[0],seen)

    def test_suggestion_and_latest_submitted_reply(self):
        with tempfile.TemporaryDirectory() as folder:
            app=App(folder)
            with app.db('work') as db:
                phone="62812345678";vid=add_villa(db,dict(title="Test villa",phone=phone))
                db.execute("INSERT INTO search_cards(villa,review,shared) VALUES(?,'contacted',0)",(vid,))
                key=queue_reply(db,vid,"whatsapp",phone,"Still available?",uid("test","initial"))
                db.execute("INSERT INTO browser_outreach VALUES(?,?,1)",(key,"run"))
                db.execute("UPDATE drafts SET state='sent' WHERE id=?",(key,))
                stamp=datetime.now(BALI)+timedelta(seconds=1)
                def inbound(text,offset):
                    ingest(db,dict(channel="whatsapp",villa=vid,thread=phone,direction="in",body=text,
                        stamp=(stamp+timedelta(seconds=offset)).isoformat()),history=True)
                inbound("Are you going to stay with your partner?",0)
            route=dict(villa=vid,channel="whatsapp",thread=phone)
            self.assertIn('six-month-old',app.action('work','suggest-reply',route)['body'])
            self.assertEqual(app.action('work','suggest-reply',dict(route,thread="another")),{})
            with app.db('work') as db:
                self.assertEqual(db.execute('select count(*) from manual_replies').fetchone()[0],1)
                key=queue_reply(db,vid,"whatsapp",phone,"My wife and daughter",uid("reply",vid))
                db.execute("UPDATE drafts SET state='queued',stamp=? WHERE id=?",((stamp+timedelta(seconds=1)).isoformat(),key))
                status=inquiry_statuses(db)[vid]
                self.assertEqual((status["needs_reply"],status["last_body"],status["delivery_state"]),(0,"My wife and daughter","queued"))
            self.assertEqual(app.action('work','suggest-reply',route),{})
            with app.db('work') as db:
                inbound("What date will you check in?",2)
                self.assertEqual(inquiry_statuses(db)[vid]["needs_reply"],1)
            self.assertIn("move in",app.action('work','suggest-reply',route)['body'])
