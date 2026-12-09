import sys
import tempfile
import unittest
from pathlib import Path
from datetime import datetime, timedelta

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from app import App
from core import add_villa, bind, ingest, BALI, uid
from inbox import inquiry_statuses, queue_reply
from photo_matches import matches
from reply_suggestions import conversation

class GalleryReplies(unittest.TestCase):
    def test_two_distinct_matching_views_of_same_size_property(self):
        a,b='abcdef01987654320011223344556677','0011223344556677abcdef0198765432'
        rows=[('first',a,'Seseh','2',0),('first',b,'Seseh','2',0),
              ('same',a[:-1]+'6','Seseh','2',0),('same',b,'Seseh','2',0),
              ('one',a,'Seseh','2',0),('one',a,'Seseh','2',0),
              ('other',a,'Seseh','1',0),('other',b,'Seseh','1',0)]
        self.assertEqual(matches(tuple(rows)),[('first','same')])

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
