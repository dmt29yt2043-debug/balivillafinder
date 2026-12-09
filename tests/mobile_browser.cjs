// Called by mobile_gateway.py with a throwaway database, account, and certificate.
const {chromium}=require('playwright');
const assert=require('node:assert/strict');

(async()=>{
  const origin=process.env.SCOUT_TEST_URL;
  const browser=await chromium.launch({
    executablePath:'/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',
    args:['--ignore-certificate-errors-spki-list='+process.env.SCOUT_TEST_CERT]
  });
  try {
    const ctx=await browser.newContext({viewport:{width:390,height:844},isMobile:true,hasTouch:true,
      httpCredentials:{username:'test',password:process.env.SCOUT_TEST_PASSWORD,origin}});
    await ctx.route('**/*',r=>new URL(r.request().url()).origin===origin?r.continue():r.abort());
    const page=await ctx.newPage(),errors=[];
    page.on('pageerror',e=>errors.push(e.message));
    await page.goto(origin);
    const menu=page.locator('nav');
    await page.locator('.shortlist-filters').waitFor();
    for(const name of ['Задания','Предложения','Вся база','Вся переписка','Просмотры','Избранное']){
      await menu.getByRole('button',{name,exact:true}).click();
      await page.locator('#view').getByRole('heading',{name,exact:true}).first().waitFor();
      assert(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth+1),'Overflow in '+name);
    }
    const tile=page.locator('.article-card').filter({hasText:'Mobile test villa'});
    await tile.getByRole('button',{pressed:true}).click();
    await tile.waitFor({state:'detached'});
    assert.equal(await page.getByRole('button',{name:'Подключения',exact:true}).count(),0);
    assert(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
    assert.deepEqual(errors,[]);
    console.log('PASS: seven mobile sections over HTTPS and favorites synchronized with Mac');
  } finally {await browser.close();}
})().catch(e=>{console.error(e);process.exitCode=1;});
