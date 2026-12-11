// Called by mobile_gateway.py with a throwaway database and certificate.
const {chromium}=require('playwright');
const assert=require('node:assert/strict');

(async()=>{
  const origin=process.env.SCOUT_TEST_URL;
  const browser=await chromium.launch({
    executablePath:'/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',
    args:['--ignore-certificate-errors-spki-list='+process.env.SCOUT_TEST_CERT]
  });
  try {
    const ctx=await browser.newContext({viewport:{width:390,height:844},isMobile:true,hasTouch:true,deviceScaleFactor:3});
    // The fixture contains local photos only. Native HTTP caching is part of this test.
    const page=await ctx.newPage(),errors=[];
    page.on('pageerror',e=>errors.push(e.message));
    await page.goto(origin);
    const menu=page.locator('nav');
    await page.locator('.shortlist-filters').waitFor();
    await page.getByRole('button',{name:'Частота обновления',exact:true}).click();
    const schedule=page.getByRole('dialog',{name:'Частота обновления'});
    await schedule.getByLabel('Обновлять чаты').selectOption('10');
    await schedule.getByText(/Следующая проверка/).waitFor();
    await schedule.getByRole('button',{name:'Закрыть'}).click();
    await page.reload();
    await page.getByRole('button',{name:'Частота обновления',exact:true}).click();
    assert.equal(await schedule.getByLabel('Обновлять чаты').inputValue(),'10');
    assert.equal(await schedule.getByLabel('Искать объявления').inputValue(),'0');
    await schedule.getByLabel('Обновлять чаты').selectOption('0');
    await schedule.getByText(/Следующая проверка/).waitFor({state:'hidden'});
    await schedule.getByRole('button',{name:'Закрыть'}).click();
    const cdp=await ctx.newCDPSession(page);
    const manifest=await cdp.send('Page.getAppManifest');
    assert.deepEqual(manifest.errors,[]);
    const app=JSON.parse(manifest.data);
    assert.equal(app.short_name,'Bali Villa Scout');
    assert.equal(app.name,app.short_name);
    assert.equal(app.display,'standalone');
    const appleName=page.locator('meta[name="apple-mobile-web-app-title"]');
    assert.equal(await appleName.getAttribute('content'),app.short_name);
    const appleIcons=await page.locator('link[rel="apple-touch-icon"]').evaluateAll(els=>els.map(el=>({src:el.href,sizes:el.getAttribute('sizes')})));
    for (const icon of [...app.icons,...appleIcons,{src:'/apple-touch-icon-precomposed.png',sizes:'180x180'}]) {
      const actual=await page.evaluate(async src=>{
        const image=new Image();
        image.src=src;
        await image.decode();
        return image.naturalWidth+'x'+image.naturalHeight;
      },icon.src);
      assert.equal(actual,icon.sizes);
    }
    for(const name of ['Задания','Предложения','Вся база','Вся переписка','Просмотры','Избранное']){
      await menu.getByRole('button',{name,exact:true}).click();
      await page.locator('#view').getByRole('heading',{name,exact:true}).first().waitFor();
      assert(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth+1),'Overflow in '+name);
    }
    const tile=page.locator('.article-card').filter({hasText:'Mobile test villa'});
    const cover=tile.locator('.listing-cover'),photo=cover.locator('.cover-open img');
    await cover.scrollIntoViewIfNeeded();
    await photo.evaluate(img=>img.decode());
    const firstURL=await photo.evaluate(img=>img.currentSrc);
    const fixture=await page.evaluate(()=>s.villas.find(v=>v.title==='Mobile test villa'));
    assert.match(firstURL,/\/640$/);
    const secondURL=await page.evaluate(url=>new URL(photoUrl(url,640),location.origin).href,fixture.photos[1].url);
    await page.waitForFunction(url=>performance.getEntriesByName(url).some(r=>r.responseEnd>0),secondURL);
    const requests=[];
    const network=await ctx.newCDPSession(page);
    await network.send('Network.enable');
    network.on('Network.responseReceived',({response})=>{
      if(response.url.includes('/scout-preview/'))requests.push(response);
    });
    await cover.locator('.cover-open').evaluate(el=>{
      function event(type,x){
        const touch=new Touch({identifier:1,target:el,clientX:x,clientY:120});
        el.dispatchEvent(new TouchEvent(type,{bubbles:true,touches:type==='touchstart'?[touch]:[],changedTouches:[touch]}));
      }
      event('touchstart',270);event('touchend',65);
    });
    assert.equal(await cover.locator('.cover-count').innerText(),'2 / 4');
    await photo.evaluate(img=>img.decode());
    assert.equal(await photo.evaluate(img=>img.currentSrc),secondURL);
    assert(!requests.some(r=>r.url===secondURL&&!r.fromDiskCache&&!r.fromPrefetchCache),'Swipe refetched a prepared image');
    assert.match(await page.evaluate(async url=>(await fetch(url)).headers.get('cache-control'),firstURL),/immutable/);
    assert(await page.evaluate(()=>{const t=Date.parse("2026-12-10T07:30:00+08:00");
      return sourceFresh(new Date(t).toISOString(),t+10800000)&&!sourceFresh(new Date(t).toISOString(),t+10800001)}));
    const desktop=await browser.newPage();
    await desktop.goto(process.env.SCOUT_TEST_LOCAL);
    await page.getByRole('button',{name:'Частота обновления',exact:true}).click();
    await desktop.locator('#start-run').click();
    await desktop.locator('#refresh').click();
    for(const view of [page,desktop]){
      await view.locator('#start-run[aria-busy="true"]').waitFor({state:'attached'});
      await view.locator('#refresh[aria-busy="true"]').waitFor({state:'attached'});
    }
    assert.equal(await page.locator('#start-run').evaluate(e=>getComputedStyle(e,'::before').width),'16px');
    await desktop.locator('#stop-run').click();
    for(const view of [page,desktop]){
      await view.locator('#start-run[aria-busy="false"]').waitFor({state:'attached'});
      await view.locator('#refresh[aria-busy="false"]').waitFor({state:'attached'});
    }
    assert(await schedule.isVisible(),'Polling closed the open mobile dialog');
    await schedule.getByRole('button',{name:'Закрыть'}).click();
    for(const width of [320,375,390,430,650]){
      await page.setViewportSize({width,height:844});
      const rects=await page.evaluate(()=>{
        const rect=selector=>{const r=document.querySelector(selector).getBoundingClientRect();return {left:r.left,right:r.right,top:r.top,bottom:r.bottom,center:r.top+r.height/2}};
        return {brand:rect('h1 img'),actions:rect('.scout-action-group'),log:rect('#run-progress summary'),overflow:document.documentElement.scrollWidth>innerWidth};
      });
      assert(!rects.overflow);
      for(const id of ['refresh','start-run']){
        const button=page.locator('#'+id);
        assert.equal(await button.locator('svg').evaluate(e=>getComputedStyle(e).width),'18px');
        const box=await button.boundingBox();
        assert(box.width>=44 && box.height>=44);
      }
      assert(Math.abs(rects.brand.center-rects.log.center)<2,'Logo and log alignment at '+width);
      if(width>=380){
        assert(Math.abs(rects.brand.center-rects.actions.center)<2);
        assert(rects.brand.right<=rects.actions.left);
      }else assert(rects.actions.top>=rects.brand.bottom);
    }
    await desktop.close();
    await tile.getByRole('button',{pressed:true}).click();
    await tile.waitFor({state:'detached'});
    assert.equal(await page.getByRole('button',{name:'Подключения',exact:true}).count(),0);
    assert(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
    assert.deepEqual(errors,[]);
    console.log('PASS: seven mobile sections over HTTPS and favorites synchronized with Mac');
  } finally {await browser.close();}
})().catch(e=>{console.error(e);process.exitCode=1;});
