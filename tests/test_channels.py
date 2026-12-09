from datetime import date
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from app import App
from inputs import save_source, scan_channel
from run_control import set_running
from core import put, setting
from telegram_sources import read_channel
from search_profile import DEFAULT_CRITERIA
from search_progress import check_end, marketplace_sources, snapshot, terminal


def page(posts,before=None):
    more=f'<a class="tme_messages_more" href="/s/RentBali?before={before}"></a>' if before else ''
    return '<meta property="og:title" content="Local Rentals"><div class="tgme_channel_info"></div>'+more+"".join(
        f'<div data-post="RentBali/{n}"><i></i><a class="tgme_widget_message_photo_wrap" style="background-image:url(https://cdn4.telesco.pe/{n}.jpg)"></a>'
        f'<div class="tgme_widget_message_text">{text}</div><time datetime="{stamp}"></time></div>' for n,stamp,text in posts)

class Channels(unittest.TestCase):
    def test_pagination_cutoff_and_property_filters(self):
        requests=[]
        listing='📍 Вилла (Переренан)<br>2 спальни<br>Месяц: 28 млн IDR'
        pages=[page([(5,'2026-12-08T12:00:00Z',listing),(6,'2026-12-09T12:00:00Z','Вилла (Чангу)<br>10 минут до Pererenan')],5),
               page([(1,'2026-12-01T12:00:00Z',listing),(2,'2026-12-01T20:00:00Z',listing),
                     (3,'2026-12-02T01:00:00Z','Pererenan villa for rent<br>2 BR, IDR 500,000,000 / year'),
                     (4,'','Недатированная вилла в Сесехе')],1)]
        def fetch(url):
            requests.append(url)
            return pages[len(requests)-1]
        name,n,items=read_channel('https://t.me/RentBali',DEFAULT_CRITERIA,date(2026,12,9),fetch)
        self.assertEqual(requests,['https://t.me/s/RentBali','https://t.me/s/RentBali?before=5'])
        self.assertEqual((name,n,len(items)),('Local Rentals',4,3))
        self.assertEqual([i['monthly_idr'] for i in items],[28000000,28000000,None])
        self.assertEqual(items[-1]['annual_idr'],500000000)
        self.assertTrue(items[0]['photos'][0]['source'].endswith('/5'))
        self.assertEqual(items[1]['published_on'],'2026-12-02')

    def test_failure_and_repeat_search_preserve_results(self):
        with tempfile.TemporaryDirectory() as directory:
            app=App(directory)
            with app.db('work') as db:
                url=save_source(db,dict(url='t.me/s/RentBali/123'))
                self.assertEqual(save_source(db,dict(url='@rentbali')),url)
                set_running(db,True)
                run=setting(db,'run_id')
                src=dict(db.execute('select * from sources where url=?',(url,)).fetchone())
                import json
                put(db,'progress_sources',json.dumps(dict.fromkeys(marketplace_sources(db),'')))
                check_end(db)
                self.assertFalse(terminal(db))
                self.assertNotEqual(snapshot(db,"work")["phase"],"complete")
            sample=page([(9,'2026-12-08T00:00:00Z','Villa in Seseh<br>2 bedrooms, IDR 22m / month')])
            def reader(url,criteria,today,active):
                return read_channel(url,criteria,date(2026,12,9),lambda _:sample,active)
            with patch('inputs.read_channel',side_effect=reader),patch('inputs.cache_image'):
                scan_channel(app,src,run)
            with app.db('work') as db:
                self.assertTrue(terminal(db))
                self.assertEqual(tuple(db.execute('select scanned,added from channel_checks').fetchone()),(1,1))
                self.assertEqual(db.execute('select count(*) from source_villas').fetchone()[0],1)
                set_running(db,True);run=setting(db,'run_id')
            with patch('inputs.read_channel',side_effect=reader),patch('inputs.cache_image'):scan_channel(app,src,run)
            with app.db('work') as db:
                self.assertEqual(tuple(db.execute('select scanned,added from channel_checks').fetchone()),(1,0))
                set_running(db,False);set_running(db,True);run=setting(db,'run_id')
            with patch('inputs.read_channel',side_effect=ValueError('Лента недоступна')):scan_channel(app,src,run)
            with app.db('work') as db:
                self.assertEqual(tuple(db.execute('select title,error from sources where url=?',(url,)).fetchone()),('Local Rentals','Лента недоступна'))
                self.assertEqual(db.execute('select count(*) from source_villas').fetchone()[0],1)
