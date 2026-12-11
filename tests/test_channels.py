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
from telegram_sources import GroupPreviewRequired, WEB_PENDING, read_channel, read_group_posts
from search_profile import DEFAULT_CRITERIA
from search_progress import check_end, marketplace_sources, snapshot, terminal


def page(posts,before=None):
    more=f'<a class="tme_messages_more" href="/s/RentBali?before={before}"></a>' if before else ''
    return '<meta property="og:title" content="Local Rentals"><div class="tgme_channel_info"></div>'+more+"".join(
        f'<div data-post="RentBali/{n}"><i></i><a class="tgme_widget_message_photo_wrap" style="background-image:url(https://cdn4.telesco.pe/{n}.jpg)"></a>'
        f'<div class="tgme_widget_message_text">{text}</div><time datetime="{stamp}"></time></div>' for n,stamp,text in posts)

class Channels(unittest.TestCase):
    def test_cached_pages_and_shared_retry_after_survive_restart(self):
        from urllib.error import HTTPError
        from unittest.mock import Mock
        from telegram_sources import telegram_read,retry_time
        from email.utils import formatdate
        with tempfile.TemporaryDirectory() as root:
            app=App(root)
            a="https://t.me/RentBali/51?embed=1"
            b="https://t.me/RentBali/52?embed=1"
            first=Mock(return_value="public original")
            self.assertEqual(telegram_read(app,a,first),"public original")
            self.assertEqual(telegram_read(App(root),a,first),"public original")
            first.assert_called_once_with(a)
            limited=Mock(side_effect=HTTPError(b,429,"Too Many Requests",{"Retry-After":"7200"},None))
            with self.assertRaisesRegex(ValueError,"попросил подождать"):telegram_read(app,b,limited)
            with self.assertRaisesRegex(ValueError,"попросил подождать"):telegram_read(App(root),b+"x",limited)
            limited.assert_called_once_with(b)
            self.assertEqual(telegram_read(app,a,first),"public original")
            self.assertEqual(retry_time(formatdate(5000,usegmt=True),1000),5000)

    def test_video_poster_is_used_only_when_post_has_no_photos(self):
        sample=page([(5,'2026-12-08T12:00:00Z','Villa in Pererenan for rent<br>2 BR')])
        jpg='<a class="tgme_widget_message_photo_wrap" style="background-image:url(https://cdn4.telesco.pe/5.jpg)"></a>'
        video='<video poster="https://cdn4.telesco.pe/still.jpg"></video>'
        def result(html):
            return read_channel('https://t.me/RentBali',DEFAULT_CRITERIA,date(2026,12,9),lambda _:html)[2][0]['photos']
        self.assertEqual(result(sample.replace(jpg,video))[0]['kind'],'video_frame')
        self.assertEqual(result(sample.replace(jpg,video+jpg))[0]['url'],'https://cdn4.telesco.pe/5.jpg')

    def test_only_group_landing_pages_use_browser_history(self):
        def load(extra):
            html='<meta property="og:title" content="Bali"><div class="tgme_page_extra">'+extra+'</div>'
            return read_channel('https://t.me/RentBali',DEFAULT_CRITERIA,date(2026,12,10),lambda _:html)
        with self.assertRaisesRegex(GroupPreviewRequired,'Bali'):load('12 350 members, 740 online')
        with self.assertRaisesRegex(ValueError,'публичную ленту'):load('@private_profile')

    def test_pagination_cutoff_and_property_filters(self):
        requests=[]
        listing='📍 Вилла (Переренан)<br>2 спальни<br>Месяц: 28 млн IDR'
        pages=[page([(5,'2026-12-08T12:00:00Z',listing),(6,'2026-12-09T12:00:00Z','Вилла (Чангу)<br>10 минут до Pererenan')],5),
               page([(1,'2026-12-04T15:59:59Z',listing),(2,'2026-12-04T16:00:00Z',listing),
                     (3,'2026-12-05T01:00:00Z','Pererenan villa for rent<br>2 BR, IDR 500,000,000 / year'),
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
        self.assertEqual(items[1]['published_on'],'2026-12-05')

    def test_group_widget_uses_original_date_and_deduplicates_ids(self):
        text='Pererenan villa for rent<br>2 BR, IDR 22m / month'
        stamps={11:'2026-12-05T15:59:59Z',12:'2026-12-05T16:00:00Z',13:'2026-12-10T18:00:00Z'}
        def fetch(url):
            n=int(url.split('?')[0].split('/')[-1])
            return page([(n,stamps[n],text)])
        args=('https://t.me/RentBali',[11,12,12,13],DEFAULT_CRITERIA,date(2026,12,10),lambda:True)
        count,items=read_group_posts(*args,fetch)
        self.assertEqual((count,[x['url'] for x in items]),(1,['https://t.me/RentBali/12']))

    def test_group_fallback_finishes_after_browser_checks_public_posts(self):
        from telegram_groups import execute
        with tempfile.TemporaryDirectory() as directory:
            app=App(directory)
            with app.db("work") as db:
                url=save_source(db,dict(url="@RentBali"))
                put(db,"search_chat","connected")
                set_running(db,True)
                run=setting(db,"run_id")
            with patch('inputs.read_channel',side_effect=GroupPreviewRequired('Rental Group')):
                result=execute(app,run,'list')
            self.assertEqual(result['groups'],[dict(url=url,title='Rental Group')])
            with app.db("work") as db:
                self.assertEqual(db.execute('select error from sources where url=?',(url,)).fetchone()[0],WEB_PENDING)
            with patch('inputs.read_group_posts',return_value=(2,[])):
                self.assertEqual(execute(app,run,'save','RentBali',[11,12]),dict(scanned=2,added=0,error=''))
                self.assertEqual(execute(app,run,'save','RentBali',[11,12]),dict(complete=True))
            self.assertFalse(execute(app,'other','list')['active'])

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
            def reader(url,criteria,today,active,fetch):
                return read_channel(url,criteria,date(2026,12,9),lambda _:sample,active)
            with patch('inputs.read_channel',side_effect=reader),patch('telegram_sources.cache_image'):
                scan_channel(app,src,run)
            with app.db('work') as db:
                self.assertTrue(terminal(db))
                self.assertEqual(tuple(db.execute('select scanned,added from channel_checks').fetchone()),(1,1))
                self.assertEqual(db.execute('select count(*) from source_villas').fetchone()[0],1)
                set_running(db,True);run=setting(db,'run_id')
            with patch('inputs.read_channel',side_effect=reader),patch('telegram_sources.cache_image'):scan_channel(app,src,run)
            with app.db('work') as db:
                self.assertEqual(tuple(db.execute('select scanned,added from channel_checks').fetchone()),(1,0))
                set_running(db,False);set_running(db,True);run=setting(db,'run_id')
            with patch('inputs.read_channel',side_effect=ValueError('Лента недоступна')):scan_channel(app,src,run)
            with app.db('work') as db:
                self.assertEqual(tuple(db.execute('select title,error from sources where url=?',(url,)).fetchone()),('Local Rentals','Лента недоступна'))
                self.assertEqual(db.execute('select count(*) from source_villas').fetchone()[0],1)
