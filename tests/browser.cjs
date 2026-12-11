// Isolated local web test. Browser network is restricted to the test server.
const {chromium}=require('playwright');
const {spawn}=require('node:child_process');
const fs=require('node:fs'),os=require('node:os'),path=require('node:path'),net=require('node:net');
const assert=require('node:assert/strict');
(async()=>{
  const tmp=fs.mkdtempSync(path.join(os.tmpdir(),'villa-panel-test-'));
  const socket=net.createServer();
  await new Promise(resolve=>socket.listen(0,'127.0.0.1',resolve));
  const port=socket.address().port;
  await new Promise(resolve=>socket.close(resolve));
  const url='http://127.0.0.1:'+port;
  const app=spawn('/usr/bin/python3',['app.py','serve','--root',tmp,'--port',String(port)],{cwd:path.resolve(__dirname,'..'),stdio:['ignore','pipe','pipe']});
  let browser;
  try{
    await new Promise((resolve,reject)=>{app.stdout.once('data',resolve);app.once('error',reject);app.once('exit',c=>reject(Error('server exit '+c)))});
    browser=await chromium.launch({headless:true,executablePath:'/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',args:['--disable-background-networking','--disable-component-update']});
    const mobile=process.env.SCOUT_MOBILE_TEST==='1';
    const ctx=await browser.newContext({viewport:{width:mobile?390:1280,height:mobile?844:900},isMobile:mobile,hasTouch:mobile});
    await ctx.route('**/*',r=>new URL(r.request().url()).origin===url?r.continue():r.abort());
    const page=await ctx.newPage();const errors=[];page.on('pageerror',e=>errors.push(e.message));
    const listing='https://www.facebook.com/marketplace/item/123/';
    const pin='https://maps.app.goo.gl/viewingPin',gallery='https://www.google.com/maps/place/test/photos';
    const sample1='/test-property-1.png',sample2='/test-property-2.png';
    const testPhotos = new Map([[sample1,'iVBORw0KGgoAAAANSUhEUgAAAAIAAAACCAIAAAD91JpzAAAAFklEQVR4nGNcqqXFwMDAxMDAwMDAAAAMUQD9qlYHFQAAAABJRU5ErkJggg=='],[sample2,'iVBORw0KGgoAAAANSUhEUgAAAAIAAAACCAIAAAD91JpzAAAAFklEQVR4nGNkaGhgYGBgYmBgYGBgAAALqgEE5z0TngAAAABJRU5ErkJggg==']]);
    await page.route('**/test-property-*.png',route=>route.fulfill({
      contentType:'image/png',body:Buffer.from(testPhotos.get(new URL(route.request().url()).pathname),'base64')
    }));
    const fixtures=[
      {id:'listed',title:'Listed villa',url:listing,photos:[]},
      {id:'gallery',title:'Villa with photos',url:pin,photos:[{url:sample1,source:gallery},{url:sample2,source:listing}],facebook_map:{url:sample2}},
      {id:'private',title:'Private villa',url:'',pin,photos:[],note:'Address supplied by the owner'}
    ];
    const api='**/api/state?mode=work';
    const messengerFailure={channel:'messenger',state:'failed',error:'Messenger ожидает выбора по восстановлению истории на этом устройстве.'};
    const started='2026-12-09T22:11:45+08:00';
    const chatFixture={id:'test-check',started,whatsapp:{state:'partial',checked:1,total:3,added:0,detail:'Нет локальной переписки: +62000001, +62000002'},
      messenger:{state:'offline',previous:{started,checked:4,total:4,added:0}}};
    const progressApi='**/api/run-progress?mode=work';
    await page.route(progressApi,async route=>{
      const response=await route.fetch(),body=await response.json();
      await route.fulfill({response,json:{...body,refresh:chatFixture}});
    });
    await page.route(api,async route=>{
      const response=await route.fetch(), body=await response.json();
      body.villas=fixtures.map(v=>({...v,available:v.id==='listed'?'available':'unknown',current_search:v.id==='gallery'}));
      body.search_cards=fixtures.map(v=>({villa:v.id,review:v.id==='private'?'contacted':'rejected',published:'2026-12-06'}));
      body.inquiries={private:messengerFailure};
      body.refresh=chatFixture;
      const today=body.now.slice(0,10);
      const weekAgo=new Date(Date.parse(today)-7*86400000).toISOString().slice(0,10);
      body.source_intake=[{day:today,source:'feed-a',title:'Лента A',count:2},
        {day:today,source:'feed-b',title:'Лента B',count:3},{day:weekAgo,source:'feed-a',title:'Лента A',count:1}];
      body.source_screening=[{day:today,source:'feed-b',title:'Лента B',seen:12,checked:8,matched:4}];
      body.proposals=fixtures.map(v=>({villa:v.id,title:v.title,url:v.url,pin,state:'confirmed',start:'2026-12-04T10:00+08:00'}));
      await route.fulfill({response,json:body});
    });
    let demoFixture=false;
    await page.route(url+'/',async route=>{
      if(!demoFixture)return route.continue();
      const response=await route.fetch();
      await route.fulfill({response,body:(await response.text()).replace('<html lang="ru">','<html lang="ru" data-mode="demo">')});
    });
    async function showFixture(demo){demoFixture=demo;await page.goto(url+(demo?'/#overview':'/'));await page.reload();await page.locator('#view > :first-child').waitFor()}
    await page.goto(url+'/#demo');
    const start=page.getByRole('button',{name:'Найти новые объявления',exact:true});
    const stop=page.locator('#stop-run');
    await page.locator('.shortlist-filters').waitFor();
    assert.equal(await page.getByRole('heading',{name:'Подбор жилья'}).count(),0);
    const tasksTab=page.getByRole('button',{name:'Задания',exact:true});
    const menu=page.locator('#tabs');
    assert.equal(await menu.locator('button svg').count(),8);
    assert.equal(await menu.getByRole('button',{name:'Обзор',exact:true}).count(),0);
    if(!mobile){
      await tasksTab.hover();
      await tasksTab.locator('.nav-tip').waitFor();
    }
    assert.equal(await menu.getByRole('button',{name:'Доступны',exact:true}).count(),0);
    assert.equal(await menu.getByRole('button',{name:'Черновики',exact:true}).count(),0);
    if(mobile)await tasksTab.tap();else await tasksTab.click();
    await page.getByRole('heading',{name:'Что искать',exact:true}).waitFor();
    const assignment=page.locator('.assignment');
    const intake=assignment.getByRole('region',{name:'Пополнение базы'});
    assert.equal(await intake.locator('.intake-total').innerText(),'5');
    assert.deepEqual(await intake.locator('tbody td').allTextContents(),['Сумма по источникам','≥12','≥8','≥4','5','Лента B','12','8','4','3','Лента A','—','—','—','2']);
    const intakeMetric=intake.getByRole('combobox',{name:'Показатель на графике'});
    await intakeMetric.selectOption('matched');
    assert.equal(await intake.locator('.intake-total').innerText(),'≥4');
    await intakeMetric.selectOption('count');
    await intake.getByRole('button',{name:'Предыдущие 7 дней'}).click();
    assert.equal(await intake.locator('.intake-total').innerText(),'1');
    await intake.locator('.intake-day').first().click();
    await intake.getByText('За этот день данных нет.').waitFor();
    await intake.getByRole('button',{name:'Следующие 7 дней'}).click();
    assert.equal(await assignment.getByRole('spinbutton',{name:'Потолок аренды, млн IDR в месяц'}).inputValue(),'40');
    const areas=assignment.getByRole('group',{name:'Районы'});
    assert.deepEqual(await areas.locator('button[aria-pressed="true"]').allTextContents(),['Seseh','Pererenan']);
    assert.equal(await assignment.getByRole('slider').count(),3);
    await page.getByRole('button',{name:'Подбор',exact:true}).click();
    assert.deepEqual((await page.locator('.shortlist-filters button').allTextContents()).map(text=>text.split(' · ')[0]),
      ['Новые','Уточняется','Переписка','Просмотр','Отклонены','Вне условий','Подумать']);
    // Exercise the merged grid and conversation previews independently of actual contacts.
    let dismissedVilla=null,agreedStart=null;
    const focusedRoute=async route=>{
      const response=await route.fetch(),data=await response.json();
      data.villas=fixtures.map(v=>({...v,available:v.id==='private'?'unknown':'available',viewable:v.id!=='private',offer_review:v.id==='gallery'?'':'pending'}));
      data.villas[0].offer_preview={direction:'out',body:'Could you send the exact pin?',state:''};
      data.villas[1].offer_preview={direction:'in',body:'Here is the map.',state:''};
      data.villas[1].agreed_start=agreedStart;
      data.search_cards=fixtures.map(v=>({villa:v.id,review:'contacted'}));
      data.inquiries=Object.fromEntries(fixtures.map(v=>[v.id,{
        reply:'Agent replied',state:'sent',last_direction:v.id==='gallery'?'out':'in',needs_reply:v.id==='gallery'||v.id===dismissedVilla?0:1,
        last_message:'incoming-'+v.id,last_revision:1,
        last_body:v.id==='gallery'?'My latest reply':'Agent replied',last_stamp:data.now
      }]));
      await route.fulfill({response,json:data});
    };
    await page.route(api,focusedRoute);
    await page.reload();
    const conversationTab=page.locator('.shortlist-filters').getByRole('button',{name:'Переписка · 3. Нужно ответить · 2'});
    await conversationTab.click();
    assert.equal(await menu.getByRole('button',{name:'Подбор',exact:true}).locator('.nav-count').isVisible(),false);
    assert.equal(await page.locator('#view .needs-reply').count(),2);
    const answered=page.locator('.article-card').filter({hasText:'My latest reply'});
    await answered.locator('.snippet-meta').getByText('Вы',{exact:true}).waitFor();
    assert.equal(await answered.locator('.reply-count').count(),0);
    const dismissApi=async route=>{
      const {action,data}=route.request().postDataJSON();
      if(action!=='dismiss-reply')return route.fallback();
      assert.deepEqual(data,{villa:'listed',message:'incoming-listed',revision:1});
      dismissedVilla=data.villa;
      await route.fulfill({json:{}});
    };
    await page.route('**/api/action',dismissApi);
    const dismissedTile=page.locator('.article-card').filter({hasText:'Listed villa'});
    await dismissedTile.getByRole('button',{name:'Нужно ответить',exact:true}).click();
    await page.getByRole('button',{name:'Переписка · 3. Нужно ответить · 1'}).waitFor();
    assert.equal(await dismissedTile.getByRole('button',{name:'Нужно ответить'}).count(),0);
    assert.equal(await page.getByRole('dialog').count(),0);
    assert(await dismissedTile.getByText('Agent replied',{exact:true}).isVisible());
    await page.unroute('**/api/action',dismissApi);
    agreedStart='2026-12-11T11:30+08:00';
    await page.reload();
    await page.getByRole('button',{name:'Переписка · 2. Нужно ответить · 1'}).click();
    assert.equal(await page.locator('#view .article-card').filter({hasText:'Villa with photos'}).count(),0);
    await page.getByRole('button',{name:'Просмотр · 1',exact:true}).click();
    assert.deepEqual(await page.locator('#view .villa-heading').allTextContents(),['Villa with photos']);
    await page.getByText('Просмотр · 2026-12-11 11:30 Бали',{exact:true}).waitFor();
    await menu.getByRole('button',{name:'Предложения',exact:true}).click();
    await page.locator('#view .article-card').first().waitFor();
    assert.deepEqual((await page.locator('#view .article-card h3').allTextContents()).sort(),['Listed villa','Villa with photos']);
    assert.equal(await menu.getByRole('button',{name:'Предложения',exact:true}).locator('.nav-count').textContent(),'2');
    assert.deepEqual(await page.locator('#view .offer-quote').allTextContents(),['Вы · Could you send the exact pin?','Агент · Here is the map.']);
    await page.unroute(api,focusedRoute);
    await page.reload();
    await page.locator('.shortlist-filters').waitFor();
    const disclosure=page.locator('#run-progress > summary');
    assert.equal(await disclosure.getAttribute('aria-label'),'Логи');
    for(const width of [1280,390,320]){
      await page.setViewportSize({width,height:850});
      const buttonBounds=await start.boundingBox(),toggleBounds=await disclosure.boundingBox();
      assert(toggleBounds.x>=buttonBounds.x+buttonBounds.width);
      if(width>=380)assert(Math.abs((toggleBounds.y+toggleBounds.height/2)-(buttonBounds.y+buttonBounds.height/2))<2);
      else assert(toggleBounds.y+toggleBounds.height<=buttonBounds.y);
      assert.equal(await stop.isVisible(),width<=650);
      await disclosure.click();
      assert(await page.locator('#run-report').isVisible());
      const logs=page.locator('#activity-report');
      assert(await logs.getByRole('heading',{name:'Поиск объявлений',exact:true}).isVisible());
      assert(await logs.getByRole('heading',{name:'Чаты',exact:true}).isVisible());
      assert(await logs.getByText('Последняя проверка Facebook Messenger · 9 дек., 22:11 · проверено 4 из 4, новых сообщений 0.').isVisible());
      assert.equal(await logs.locator('li:visible').count(),0);
      assert(await start.isEnabled());
      assert(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
      await page.keyboard.press('Escape');
      assert.equal(await page.locator('#run-progress').getAttribute('open'),null);
    }
    await page.setViewportSize({width:mobile?390:1280,height:mobile?844:900});
    assert.equal(await page.locator('#sync-result').count(),0);
    await page.locator('nav').getByRole('button',{name:'Вся переписка',exact:true}).click();
    const missingChats=page.locator('#sync-result details');
    assert.equal(await missingChats.locator('li:visible').count(),0);
    await missingChats.getByText('Номера без истории на этом Mac · 2').click();
    assert.equal(await missingChats.locator('li:visible').count(),2);
    await page.locator('nav').getByRole('button',{name:'Подбор',exact:true}).click();
    assert(await start.isEnabled() && await stop.isDisabled());
    assert.equal(await page.getByRole('heading',{name:'Bali Villa Scout',level:1}).count(),1);
    assert.equal(await page.locator('#status').count(),0);
    assert.equal(await page.getByRole('button',{name:'Тестовый прогон',exact:true}).count(),0);
    await start.click();await page.locator('#run-progress[data-phase="offline"]').waitFor();
    assert.equal(await start.getAttribute('aria-busy'),'true');
    assert.equal(await start.evaluate(b=>getComputedStyle(b,'::before').animationName),'button-spin');
    assert(await stop.isVisible());
    assert.equal(await page.locator('#run-progress').getAttribute('open'),null);
    await page.locator('#run-progress > summary').click();
    await page.getByText('Ожидаем проверку в браузере',{exact:true}).waitFor();
    const meter=page.getByRole('progressbar',{name:'Проверено объявлений'});
    assert.equal(await meter.getAttribute('aria-valuenow'),'0');
    assert.equal(await meter.getAttribute('aria-valuemax'),'15');
    const bridgeHeaders={'X-Villa-Key':fs.readFileSync(path.join(tmp,'bridge.key'),'utf8').trim()};
    async function bridge(command,data={}){
      const response=await page.request.post(url+'/bridge/'+command,{headers:bridgeHeaders,data});
      assert.equal(response.status(),200);return response.json();
    }
    const run=(await bridge('run-status')).run;
    for(let i=0;i<2;i++){
      const source=await bridge('source-plan',{run});
      await bridge('source-result',{run,url:source.url,items:[]});
    }
    await page.getByText('Проверка партии завершена',{exact:true}).waitFor();
    assert(await start.isEnabled() && await stop.isDisabled());
    await start.click();await page.getByText('Ожидаем проверку в браузере',{exact:true}).waitFor();
    assert.notEqual((await bridge('run-status')).run,run);
    await page.reload();await page.locator('#start-run[aria-busy="true"]').waitFor();
    assert.equal(await start.getAttribute('aria-busy'),'true');
    assert.equal(await page.locator('#run-progress').getAttribute('open'),null);
    await page.locator('#run-progress > summary').click();
    await page.getByText('Ожидаем проверку в браузере',{exact:true}).waitFor();
    await stop.click();await page.locator('#start-run:enabled').waitFor();
    await page.reload();await page.locator('.shortlist-filters').waitFor();
    assert(await start.isEnabled() && await stop.isDisabled());
    const area=await ctx.newPage();
    await area.goto(url+'/area.html');
    await area.getByLabel('Координаты или ссылка Google Maps').fill('-8.646,115.130');
    await area.getByRole('button',{name:'Проверить точку'}).click();
    await area.getByText('Внутри контура',{exact:true}).waitFor();
    for(const [point,label] of [['-8.629035,115.150000','За контуром'],['-8.667281,115.139354','У границы · уточнить точку виллы']]){
      await area.getByLabel('Координаты или ссылка Google Maps').fill(point);
      await area.getByRole('button',{name:'Проверить точку'}).click();
      await area.getByText(label,{exact:true}).waitFor();
    }
    await area.close();
    await page.goto(url+'/#overview');await page.reload();
    await page.getByRole('heading',{name:'Координатор'}).waitFor();
    assert.equal(await page.getByRole('link',{name:'Объявление в Facebook'}).getAttribute('href'),listing);
    assert.equal(await page.getByRole('link',{name:'Фото виллы'}).getAttribute('href'),gallery);
    await page.locator('nav').getByRole('button',{name:'Вся база',exact:true}).click();
    const galleryTile=page.locator('.card').filter({hasText:'Villa with photos'}).first();
    const mediaSize=await galleryTile.evaluate(card=>{
      const coverNode=card.querySelector('.listing-cover');
      const cover=coverNode.getBoundingClientRect();
      const map=card.querySelector('.listing-map-preview').getBoundingClientRect();
      return [cover.width,cover.height,map.width,map.height,map.top-cover.bottom,parseFloat(getComputedStyle(coverNode).getPropertyValue('--cover-gap'))];
    });
    assert(Math.abs(mediaSize[0]-mediaSize[2])<0.05,'Map should match the cover width');
    assert(Math.abs(mediaSize[1]*3/8-mediaSize[3])<0.05,'Map should be three-eighths of the cover height');
    assert(Math.abs(mediaSize[4]-mediaSize[5]*2/3)<0.05,'Map gap should be reduced by one third');
    assert.equal(await galleryTile.locator('.listing-map-preview figcaption').count(),0);
    // Old open pages used a row of seven thumbnail buttons.
    for(const width of [1396,360]){
      await page.setViewportSize({width,height:840});
      const contained=await galleryTile.evaluate(card=>{
        const row=document.createElement('div');
        row.className='photo-pair';
        for(let i=0;i<7;i++){
          const button=document.createElement('button');button.className='photo-circle';
          row.append(button);
        }
        card.append(row);
        const bounds=card.getBoundingClientRect();
        const fits=[...row.children].every(button=>{
          const b=button.getBoundingClientRect();
          return b.width>0&&b.left>=bounds.left&&b.right<=bounds.right+1;
        });
        row.remove();
        return fits;
      });
      assert(contained,'Seven thumbnails should fit the card at '+width+'px');
    }
    await page.setViewportSize({width:mobile?390:1280,height:mobile?844:900});
    assert.equal(await page.locator('#view .villa-heading').count(),3);
    const decisions=page.getByRole('group',{name:'Отбор вилл'}),availability=page.getByRole('group',{name:'Доступность виллы'});
    await page.getByRole('button',{name:'Вся база · 3'}).click();
    await decisions.getByRole('button',{name:'Отклонены',exact:true}).click();
    assert.equal(await page.locator('#view .villa-heading').count(),2);
    await availability.getByRole('button',{name:'Доступность неизвестна'}).click();
    assert.equal(await page.locator('#view .villa-heading').count(),1);
    await galleryTile.getByText('Отклонены',{exact:true}).waitFor();
    await galleryTile.getByText('Опубликовано 6 дек',{exact:true}).waitFor();
    await availability.getByRole('button',{name:'Свободна',exact:true}).click();
    assert.deepEqual(await page.locator('#view .villa-heading').allTextContents(),['Listed villa']);
    await availability.getByRole('button',{name:'Любая'}).click();
    await decisions.getByRole('button',{name:'Все решения'}).click();
    await page.getByRole('button',{name:'Этот прогон · 1'}).click();
    await galleryTile.getByRole('button',{name:'Следующее фото'}).click();
    const messengerThread='https://www.facebook.com/messages/e2ee/t/789';
    let manualSends=0,noteSends=0,lastSentBody='',manualViewing=0;
    const suggestion='Thanks for the location!';
    const chatApi=async route=>{
      const request=route.request().postDataJSON();
      if(request?.action==='villa-status'&&request.data.villa==='gallery'){
        manualViewing=Number(request.data.status==='viewing_agreed');
        return route.fulfill({json:{available:'unknown',manual_viewing:manualViewing,visit:'none',closed:0}});
      }
      if(request?.action==='manual-reply'){manualSends++;lastSentBody=request.data.body;return route.fulfill({json:{}})}
      if(request?.action==='send-notes'){
        noteSends++; assert(request.data.nonce);
        assert.equal(request.data.notes,'Уточни про шум');
        assert.equal(request.data.thread,'62812345678');
        return route.fulfill({json:{state:'composing'}});
      }
      if(request?.action==='suggest-reply'&&request.data.villa==='gallery'){
        const answer=request.data.channel==='whatsapp'?{id:'test-pin',revision:1,body:suggestion}:{};
        return route.fulfill({json:answer});
      }
      if(request?.action==='villa-detail'&&request.data.villa==='private'){
        return route.fulfill({json:{contact:messengerFailure,available:'unknown',messages:[],replies:[],routes:[{channel:'messenger',thread:listing}]}});
      }
      if(request?.action!=='villa-detail'||request.data.villa!=='gallery')return route.continue();
      const previous='2026-12-09T20:15:00+08:00',latest='2026-12-09T20:30:00+08:00';
      await route.fulfill({json:{
        available:'unknown',manual_viewing:manualViewing,personal_note:'',replies:[],
        messages:[
          {villa:'gallery',channel:'messenger',thread:messengerThread,stamp:previous,body:'The house is here ('+pin+').',direction:'in'},
          {id:'test-pin',revision:1,villa:'gallery',channel:'whatsapp',thread:'62812345678',stamp:latest,body:'Here is the location: -8.646, 115.130',direction:'in'}
        ],
        routes:[{channel:'whatsapp',thread:'62812345678'},{channel:'messenger',thread:listing},{channel:'messenger',thread:messengerThread}]
      }});
    };
    await page.route('**/api/action',chatApi);
    await galleryTile.getByRole('button',{name:/Открыть карточку · Villa with photos · фото 2/}).click();
    const detail=page.getByRole('dialog',{name:'Карточка виллы'});
    await detail.locator('.villa-heading-meta').getByText('Цена не указана').waitFor();
    const whatsappLink=detail.getByRole('link',{name:'Открыть в WhatsApp',exact:true});
    const messengerLink=detail.getByRole('link',{name:'Открыть в Facebook Messenger',exact:true});
    await whatsappLink.waitFor();
    const statusMenu=detail.getByRole('combobox',{name:'Доступность виллы'});
    await statusMenu.selectOption({label:'Просмотр согласован'});
    await detail.locator('.flag.green').filter({hasText:'Просмотр согласован'}).waitFor();
    assert.equal(await statusMenu.inputValue(),'unknown');
    await statusMenu.selectOption({label:'Снять отметку о просмотре'});
    await detail.locator('.flag.green').filter({hasText:'Просмотр согласован'}).waitFor({state:'hidden'});
    const mapLink=detail.getByRole('link',{name:'Открыть в картах',exact:true});
    const messagePin=detail.locator('.message-list').getByRole('link',{name:pin,exact:true});
    assert.equal(await messagePin.getAttribute('href'),pin);
    assert.equal(await messagePin.getAttribute('target'),'_blank');
    assert.equal(await messagePin.evaluate(a=>a.parentElement.textContent),'The house is here ('+pin+').');
    assert.equal(await mapLink.getAttribute('href'),'https://www.google.com/maps/search/?api=1&query=-8.646%2C115.13');
    assert.equal(await mapLink.getAttribute('target'),'_blank');
    assert.equal(await whatsappLink.getAttribute('href'),'whatsapp://send?phone=62812345678');
    assert.equal(await whatsappLink.getAttribute('target'),null);
    assert.equal(await detail.locator('.conversation-number').innerText(),'+62812345678');
    assert.equal(await messengerLink.getAttribute('href'),messengerThread);
    assert.equal(await messengerLink.getAttribute('target'),'_blank');
    assert.deepEqual(await detail.locator('.conversation-links a').allTextContents(),['Открыть','Открыть в Facebook Messenger']);
    assert.equal(await whatsappLink.locator('img').getAttribute('alt'),'');
    await detail.getByRole('button',{name:'Вернуть в подбор',exact:true}).waitFor();
    const viewer=page.getByRole('dialog',{name:'Увеличенные фотографии'});
    assert.equal(await detail.locator('.gallery-count').innerText(),'2 / 2');
    await detail.getByRole('button',{name:'Следующее фото'}).click();
    assert.equal(await detail.locator('.gallery-frame img').getAttribute('src'),sample1);
    assert.equal(await detail.locator('canvas').isVisible(),false);
    await detail.getByRole('button',{name:'Предыдущее фото'}).click();
    assert.equal(await detail.locator('.gallery-count').innerText(),'2 / 2');
    await detail.getByRole('button',{name:'Увеличить фото',exact:true}).click();
    assert.equal(await viewer.locator('.gallery-count').innerText(),'2 / 2');
    await viewer.getByRole('button',{name:'Следующее фото'}).click();
    await viewer.getByRole('button',{name:'Закрыть'}).click();
    assert.equal(await detail.locator('.gallery-count').innerText(),'1 / 2');
    const composer=detail.getByLabel('Текст ответа');
    assert.equal(await composer.inputValue(),'');
    const preview=detail.locator('.reply-suggestion');
    await preview.getByText(suggestion,{exact:true}).waitFor();
    await detail.getByRole('button',{name:'Вставить предложенный ответ'}).click();
    assert.equal(await composer.inputValue(),suggestion);
    await composer.fill('');
    await preview.getByText(suggestion,{exact:true}).waitFor();
    assert.equal(manualSends,0);
    await detail.getByRole('button',{name:'Взять мысли и ответить'}).click();
    await detail.getByLabel('Мои мысли').fill('Уточни про шум');
    await detail.getByRole('button',{name:'Отправить',exact:true}).click();
    await detail.getByText('Принято. Подготовим и отправим ответ в этот чат.').waitFor();
    assert.equal(noteSends,1);
    assert.equal(manualSends,0);
    await detail.getByRole('button',{name:'Написать ответ',exact:true}).click();
    await composer.fill('Thanks, we will check the map.');
    await detail.getByRole('button',{name:'Закрыть'}).click();
    await galleryTile.getByRole('button',{name:/Открыть карточку · Villa with photos · фото/}).click();
    await detail.getByRole('link',{name:'Открыть в WhatsApp'}).waitFor();
    assert.equal(await composer.inputValue(),'Thanks, we will check the map.');
    assert.equal(manualSends,0);
    await composer.focus();
    const beforeKey=await detail.locator('.gallery-count').innerText();
    await page.keyboard.press('ArrowRight');
    assert.equal(await detail.locator('.gallery-count').innerText(),beforeKey);
    await detail.getByRole('button',{name:'Отправить',exact:true}).click();
    await detail.getByText(/Ответ в очереди/).waitFor();
    assert.equal(lastSentBody,'Thanks, we will check the map.');
    assert.equal(manualSends,1);
    await detail.getByRole('button',{name:'Закрыть'}).click();
    await page.goto(url+'/#overview');await page.reload();
    const privateCard=page.locator('.card').filter({hasText:'Private villa'});
    await privateCard.getByText('Карточка виллы').click();
    await privateCard.getByText('Address supplied by the owner').waitFor();
    await page.locator('nav').getByRole('button',{name:'Подбор',exact:true}).click();
    await page.getByRole('button',{name:/^Уточняется · /}).click();
    const blockedTile=page.locator('.article-card').filter({hasText:'Private villa'});
    await blockedTile.getByText('Запрос агенту не отправлен',{exact:true}).waitFor();
    await blockedTile.getByText('Messenger просит восстановить историю чатов.',{exact:true}).waitFor();
    assert.equal(await blockedTile.getByRole('button',{name:'Фото и карта'}).count(),0);
    await blockedTile.getByRole('button',{name:'Открыть карточку · Private villa',exact:true}).click();
    await detail.getByText('Запрос агенту не отправлен',{exact:true}).waitFor();
    assert.equal(await detail.getByText('Сообщение агенту',{exact:true}).count(),0);
    assert(await detail.locator('.contact-status').evaluate(el=>
      Boolean(el.compareDocumentPosition(el.parentElement.querySelector('.message-list')) & Node.DOCUMENT_POSITION_PRECEDING)));
    assert.equal(await mapLink.getAttribute('href'),pin);
    const restoreHistory=detail.getByRole('link',{name:'Открыть Messenger для восстановления'});
    await restoreHistory.waitFor();
    assert.equal(await restoreHistory.getAttribute('href'),'https://www.facebook.com/messages/');
    assert.equal(await detail.getByRole('link',{name:'Открыть в Facebook Messenger',exact:true}).count(),0);
    await detail.getByRole('button',{name:'Закрыть'}).click();
    await page.unroute('**/api/action',chatApi);
    await page.unroute(api);
    await page.unroute(progressApi);
    await showFixture(true);
    await page.getByText('Villa Sari · сад в Переренане',{exact:true}).first().waitFor();
    await page.getByRole('button',{name:'Подтвердить время',exact:true}).click();
    await page.getByText('Резерв',{exact:true}).first().waitFor();
    assert.equal(await page.locator('nav').getByRole('button',{name:'Черновики'}).count(),0);
    const demoState=await page.request.get(url+'/api/state?mode=demo').then(r=>r.json());
    assert(demoState.drafts.some(d=>/Thank you, see you at the villa at/.test(d.body)));
    for(const tab of ['Вся база','Вся переписка','Просмотры','Задания','Подключения']){
      await page.locator('nav').getByRole('button',{name:tab,exact:true}).click();
      assert(await page.locator('#view h2, #view .shortlist-filters').count());
    }
    await page.locator('nav').getByRole('button',{name:'Вся база',exact:true}).click();
    await page.getByRole('button',{name:'Villa Sari · сад в Переренане',exact:true}).click();
    const dialog=page.getByRole('dialog');
    await dialog.getByLabel('Статус виллы').selectOption('unsuitable');
    await dialog.getByText('Статус сохранён').waitFor();
    await dialog.getByLabel('Текст ответа').fill('Thanks for the pin!');
    await dialog.getByRole('button',{name:'Отправить',exact:true}).click();
    await dialog.locator('.bubble').getByText('Thanks for the pin!').waitFor();
    await dialog.getByRole('button',{name:'Закрыть',exact:true}).click();
    await page.getByRole('button',{name:'Не подошла',exact:true}).click();
    await page.getByRole('button',{name:'Villa Sari · сад в Переренане',exact:true}).waitFor();
    const refresh=page.getByRole('button',{name:'Обновить чаты',exact:true});
    let releaseRefresh;
    const delayedRefresh=new Promise(resolve=>releaseRefresh=resolve);
    const holdRefresh=async route=>{
      if(route.request().postDataJSON()?.action==='refresh-chats')await delayedRefresh;
      await route.continue();
    };
    await page.route('**/api/action',holdRefresh);
    await refresh.click();
    assert.equal(await refresh.getAttribute('aria-busy'),'true');
    assert.equal(await refresh.locator('.action-accent').evaluate(svg=>getComputedStyle(svg).animationName),'button-spin');
    releaseRefresh();
    await page.locator('#refresh[aria-busy="false"]').waitFor();
    await page.unroute('**/api/action',holdRefresh);
    assert.equal(await page.locator('#sync-result').count(),0);
    await page.locator('nav').getByRole('button',{name:'Вся переписка',exact:true}).click();
    await page.locator('#sync-result').getByText(/WhatsApp · проверено/).waitFor();
    await showFixture(false);
    await tasksTab.click();
    assert.equal(await page.locator('nav').getByRole('button',{name:'Источники',exact:true}).count(),0);
    const budgetField=assignment.getByRole('spinbutton',{name:'Потолок аренды, млн IDR в месяц'});
    const berawa=areas.getByRole('button',{name:'Berawa',exact:true});
    await berawa.click();
    await assignment.getByRole('slider',{name:'Потолок аренды — ползунок'}).fill('45.5');
    assert.equal(await budgetField.inputValue(),'45.5');
    const saveCriteria=assignment.getByRole('button',{name:'Сохранить условия'});
    await saveCriteria.click();
    await assignment.getByText('Условия сохранены для следующего поиска.').waitFor();
    await page.reload();
    await tasksTab.click();
    assert.equal(await berawa.getAttribute('aria-pressed'),'true');
    assert.equal(await budgetField.inputValue(),'45.5');
    await berawa.click();
    await budgetField.fill('40');
    await saveCriteria.click();
    await assignment.getByText('Условия сохранены для следующего поиска.').waitFor();
    const sourceForm=assignment.locator('form').filter({has:page.getByRole('heading',{name:'Добавить источник',exact:true})});
    assert.equal(await sourceForm.locator('input, textarea, select').count(),1);
    await sourceForm.getByLabel('Ссылка',{exact:true}).fill(listing);
    await page.getByRole('button',{name:'Добавить источник'}).click();
    await page.locator('.source-card a[href="'+listing+'"]').waitFor();
    await showFixture(true);
    await page.getByRole('button',{name:'Начать тест заново'}).click();
    const sari=page.locator('.card').filter({hasText:'Villa Sari'});
    await sari.getByRole('button',{name:'Отклонить',exact:true}).click();
    await page.getByRole('dialog').getByRole('button',{name:'Назад'}).click();
    await sari.getByRole('button',{name:'Отклонить',exact:true}).click();
    await page.getByLabel('Личный комментарий',{exact:false}).fill('Далеко от пляжа');
    await page.getByRole('dialog').getByRole('button',{name:'Отклонить',exact:true}).click();
    for(const section of ['Предложения','Просмотры']){
      await page.locator('nav').getByRole('button',{name:new RegExp('^'+section)}).click();
      const history=page.locator('.reject-history');
      await history.locator('summary').click();
      await history.getByText('Далеко от пляжа',{exact:true}).waitFor();
    }
    await showFixture(false);
    if(process.env.VILLA_TEST_SCREENSHOT){
      await start.click();await page.locator('#run-progress[data-phase="offline"]').waitFor();
      await page.request.post(url+'/api/action',{headers:{Origin:url},data:{mode:'work',action:'villa',data:{title:'Test Villa Pererenan',url:'https://www.facebook.com/marketplace/item/801/',picked:true}}});
      await page.reload();
      await page.locator('nav').getByRole('button',{name:'Вся переписка'}).click();
      const bytes=fs.readFileSync(process.env.VILLA_TEST_SCREENSHOT).toString('base64');
      await page.evaluate(b=>{
        const dt=new DataTransfer();
        dt.items.add(new File([Uint8Array.from(atob(b),c=>c.charCodeAt(0))],'chat.png',{type:'image/png'}));
        document.dispatchEvent(new ClipboardEvent('paste',{clipboardData:dt,bubbles:true,cancelable:true}));
      },bytes);
      await page.getByRole('heading',{name:'Проверка перед сохранением'}).waitFor();
      assert(await page.getByLabel('Текст сообщения').count()>0);
      await page.getByLabel('Вилла на скриншоте').selectOption({label:'Test Villa Pererenan'});
      await page.getByRole('button',{name:'Сохранить выбранные сообщения'}).click();
      await page.getByText(/Сохранено сообщений:/).waitFor();
    }
    await page.locator('nav').getByRole('button',{name:'Подключения'}).click();
    await page.getByRole('button',{name:'Показать ключ сопряжения'}).click();
    await page.getByText('Сохранено',{exact:true}).waitFor();
    await page.setViewportSize({width:390,height:844});
    await page.goto(url+'/#overview');await page.reload();
    assert(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth+2),'mobile overflow');
    async function workAction(action,data={}){
      const response=await page.request.post(url+'/api/action',{headers:{Origin:url},data:{mode:'work',action,data}});
      assert.equal(response.status(),200);return response.json();
    }
    await workAction('start-run');
    const testTitle='Restore a reviewed villa';
    const day=new Intl.DateTimeFormat('en-CA',{timeZone:'Asia/Makassar',year:'numeric',month:'2-digit',day:'2-digit'}).format(new Date());
    const newPhotos=Array.from({length:13},(_,i)=>({url:'https://example.com/property-'+i+'.png',data:testPhotos.get(sample1)}));
    const saved=await workAction('villa',{title:testTitle,area:'Seseh',beds:'1',monthly_idr:20000000,monthly_extras_idr:500000,published_on:day,photos:newPhotos});
    await workAction('villa',{title:'Villa with yearly lease',area:'Seseh',beds:'2',lease_term:'yearly',annual_idr:250000000,published_on:day});
    await workAction('search-review',{villa:saved.id,choice:'rejected'});
    await workAction('stop-run');
    await page.goto(url);
    await page.getByRole('button',{name:/^Отклонены ·/}).click();
    await page.getByRole('button',{name:testTitle,exact:true}).click();
    await page.getByRole('dialog').getByRole('button',{name:'Вернуть в подбор'}).click();
    await page.getByRole('button',{name:'Показать',exact:true}).click();
    await page.getByRole('button',{name:testTitle,exact:true}).waitFor();
    const restored=await page.request.get(url+'/api/state?mode=work').then(r=>r.json());
    assert.equal(restored.search_cards.find(c=>c.villa===saved.id).review,'new');
    assert.equal(restored.villas.find(v=>v.id===saved.id).photos.length,12);
    const savedTile=page.locator('.article-card').filter({has:page.getByRole('button',{name:testTitle,exact:true})});
    assert.deepEqual(await savedTile.locator('.row button').allTextContents(),['Отклонить','Узнать доступность','Подумать']);
    assert.equal(await savedTile.getByText(day,{exact:false}).count(),0);
    assert.equal(await page.getByRole('button',{name:'Все после очистки',exact:true}).count(),0);
    await savedTile.getByRole('button',{name:'В избранное',exact:true}).click();
    await savedTile.getByRole('button',{name:'Убрать из избранного'}).waitFor();
    await page.reload();
    await page.locator('nav').getByRole('button',{name:'Избранное'}).click();
    await savedTile.getByRole('button',{name:testTitle,exact:true}).click();
    await detail.getByRole('button',{name:'Предыдущее фото',exact:true}).click();
    assert.equal(await detail.locator('.gallery-count').innerText(),'12 / 12');
    const lastPhoto=await page.request.get(url+'/photos/work/'+saved.id+'/12');
    assert.equal(lastPhoto.status(),200);
    assert.equal(lastPhoto.headers()['content-type'],'image/png');
    assert.match(await detail.locator('.villa-heading-meta').innerText(),/Seseh · 20\s000\s000 IDR \/ мес\./);
    await detail.getByText(/Итого · 20\s500\s000 IDR/).waitFor();
    assert.equal(await detail.locator('.favorite-button').count(),0);
    await detail.locator('.card-gallery + .villa-review-actions').waitFor();
    assert.deepEqual(await detail.locator('.villa-review-actions button').allTextContents(),['Узнать доступность','Отклонить','Подумать']);
    assert.equal(await detail.getByRole('button',{name:'Узнать доступность',exact:true}).count(),1);
    await detail.getByLabel('Доступность виллы',{exact:true}).selectOption('available');
    await detail.getByText('Статус сохранён',{exact:true}).waitFor();
    assert.equal(await detail.getByLabel('Доступность виллы',{exact:true}).inputValue(),'available');
    await detail.getByRole('button',{name:'Подумать',exact:true}).click();
    await page.locator('#feedback').getByText('Вилла в «Подумать».').waitFor();
    await savedTile.getByRole('button',{name:'Убрать из избранного'}).click();
    await page.getByText('Здесь появятся виллы, которые ты отметишь сердечком.').waitFor();
    await page.locator('nav').getByRole('button',{name:'Подбор',exact:true}).click();
    await page.getByRole('button',{name:/^Подумать ·/}).click();
    const yearlyTile=page.locator('.article-card').filter({hasText:'Villa with yearly lease'});
    await yearlyTile.getByText('Годовая аренда',{exact:true}).waitFor();
    assert.equal(await page.getByRole('button',{name:/^Yearly/}).count(),0);
    await savedTile.getByRole('button',{name:testTitle,exact:true}).click();
    await page.getByRole('dialog').getByRole('button',{name:'Убрать из «Подумать»'}).click();
    await page.locator('#feedback').getByText('Вилла возвращена в подбор.').waitFor();
    assert.equal(await savedTile.count(),0);
    await workAction('search-review',{villa:saved.id,choice:'rejected'});
    await page.reload();
    await page.getByRole('button',{name:/^Отклонены ·/}).click();
    await savedTile.getByRole('button',{name:testTitle,exact:true}).click();
    await page.getByRole('dialog').getByRole('button',{name:'Подумать',exact:true}).click();
    await page.locator('#feedback').getByText('Вилла в «Подумать».').waitFor();
    const deferred=await page.request.get(url+'/api/state?mode=work').then(r=>r.json());
    assert.equal(deferred.search_cards.find(c=>c.villa===saved.id).review,'thinking');
    assert.equal(deferred.drafts.filter(d=>d.villa===saved.id).length,0);
    await page.getByRole('button',{name:/^Подумать ·/}).click();
    await savedTile.getByRole('button',{name:testTitle,exact:true}).click();
    await detail.getByLabel('Доступность виллы',{exact:true}).selectOption({label:'Не подходит'});
    await detail.getByRole('button',{name:'Вернуть в подбор',exact:true}).waitFor();
    assert.equal(await detail.getByRole('button',{name:'Узнать доступность',exact:true}).count(),0);
    assert.equal(await detail.getByLabel('Доступность виллы',{exact:true}).inputValue(),'unsuitable');
    await detail.getByRole('button',{name:'Закрыть',exact:true}).click();
    await page.reload();
    await page.getByRole('button',{name:/^Отклонены ·/}).click();
    await savedTile.getByRole('button',{name:testTitle,exact:true}).click();
    assert.equal(await detail.getByLabel('Доступность виллы',{exact:true}).inputValue(),'unsuitable');
    await detail.getByRole('button',{name:'Закрыть',exact:true}).click();
    await workAction('start-run');
    const excludedTitle='Villa over budget';
    const excluded=await workAction('villa',{title:excludedTitle,url:listing,area:'Seseh',beds:'2',monthly_idr:45_000_000,published_on:day});
    await page.reload();
    const excludedTab=page.getByRole('button',{name:/^Вне условий ·/});
    const excludedTile=page.locator('.article-card').filter({hasText:excludedTitle});
    await excludedTab.click();
    await excludedTile.getByText('Цена вне бюджета',{exact:true}).waitFor();
    assert.deepEqual(await excludedTile.locator('.row button').allTextContents(),['Отклонить','Узнать доступность','Подумать']);
    await excludedTile.getByRole('button',{name:'Подумать',exact:true}).click();
    await page.getByRole('button',{name:/^Подумать ·/}).click();
    await excludedTile.getByRole('button',{name:'Убрать из «Подумать»'}).click();
    await excludedTab.click();
    await excludedTile.getByRole('button',{name:excludedTitle,exact:true}).click();
    await detail.getByText('Цена вне бюджета',{exact:true}).waitFor();
    await detail.getByRole('button',{name:'Отклонить',exact:true}).click();
    await page.getByRole('button',{name:/^Отклонены ·/}).click();
    await excludedTile.getByRole('button',{name:'Вернуть в подбор',exact:true}).click();
    await excludedTab.click();
    await excludedTile.getByRole('button',{name:'Узнать доступность',exact:true}).click();
    await excludedTile.waitFor({state:'detached'});
    const queued=await page.request.get(url+'/api/state?mode=work').then(r=>r.json());
    assert.equal(queued.search_cards.find(c=>c.villa===excluded.id).review,'contacted');
    assert.equal(queued.drafts.filter(d=>d.villa===excluded.id).length,1);
    await workAction('stop-run');
    const stoppedState=await page.request.get(url+'/api/state?mode=work').then(r=>r.json());
    assert.equal(stoppedState.search_cards.find(c=>c.villa===excluded.id).review,'excluded');
    assert.deepEqual(errors,[]);
    const blocked=await fetch(url+'/api/action',{method:'POST',headers:{'Content-Type':'application/json','Origin':'https://example.org'},body:'{}'});
    assert.equal(blocked.status,403);
    const unauthorized=await fetch(url+'/bridge/catalog',{method:'POST',headers:{'Content-Type':'application/json'},body:'{}'});
    assert.equal(unauthorized.status,403);
    console.log('PASS: shortlist stages, viewing agreements, reply dismissal, demo approval and request guards');
  }finally{
    if(browser)await browser.close();
    app.kill();fs.rmSync(tmp,{recursive:true,force:true});
  }
})().catch(e=>{console.error(e.stack);process.exitCode=1});
