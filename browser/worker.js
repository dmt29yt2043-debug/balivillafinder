"use strict";
const endpoint="http://127.0.0.1:8766/bridge/";
async function api(path,data){
  const {token}=await chrome.storage.local.get("token");
  if(!token)throw Error("Введите ключ из локальной панели");
  const res=await fetch(endpoint+path,{method:"POST",headers:{"Content-Type":"application/json","X-Villa-Key":token},body:JSON.stringify(data)});
  const r=await res.json();if(!res.ok)throw Error(r.error||"Проверьте ключ и локальную панель");return r;
}
async function active(run){
  const status=await api("run-status",{});
  return status.running && status.run===run;
}
async function read(tab,op,opts){
  const r=await chrome.tabs.sendMessage(tab,{op,opts});if(!r||r.error)throw Error(r?.error||"Обновите открытую вкладку");return r.ok;
}
async function cachePhotos(listing){
  for(const p of listing.photos||[]){
    try{
      const url=new URL(p.url);
      if(url.protocol!=="https:"||!url.hostname.endsWith(".fbcdn.net"))continue;
      const response=await fetch(url,{credentials:"omit",referrerPolicy:"no-referrer"});
      if(!response.ok)continue;
      const blob=await response.blob();
      if(!blob.type.startsWith("image/")||blob.size>8000000)continue;
      const bitmap=await createImageBitmap(blob);
      try{
        const scale=Math.min(1,640/Math.max(bitmap.width,bitmap.height));
        const canvas=new OffscreenCanvas(Math.max(1,Math.round(bitmap.width*scale)),Math.max(1,Math.round(bitmap.height*scale)));
        canvas.getContext("2d").drawImage(bitmap,0,0,canvas.width,canvas.height);
        const thumbnail=await canvas.convertToBlob({type:"image/jpeg",quality:.8});
        const bytes=new Uint8Array(await thumbnail.arrayBuffer());
        if(bytes.length<=400000){
          let raw="";
          for(let i=0;i<bytes.length;i+=8192)raw+=String.fromCharCode(...bytes.subarray(i,i+8192));
          p.data=btoa(raw);
        }
      }finally{bitmap.close()}
    }catch{/* The source URL is still available when local caching fails. */}
  }
  return listing;
}
async function openPhotos(){
  const status=await api("run-status",{});
  if(!status.running)throw Error("Прогон остановлен");
  const catalog=await api("catalog",{});
  const itemKey=s=>String(s||"").match(/^https:\/\/www\.facebook\.com\/marketplace\/item\/(\d+)(?:[/?#]|$)/)?.[1];
  const known=new Map(catalog.villas.filter(v=>v.available!=="unavailable"&&v.cached_photos<12).map(v=>[itemKey(v.url),v.available==="available"?0:1]).filter(([key])=>key));
  const open=await chrome.tabs.query({url:"https://www.facebook.com/marketplace/item/*"});
  const tabs=open.filter(tab=>known.has(itemKey(tab.url))).sort((a,b)=>known.get(itemKey(a.url))-known.get(itemKey(b.url))).slice(0,15);
  let updated=0,skipped=0;
  for(const tab of tabs){
    if(!await active(status.run))break;
    try{
      const listing=await read(tab.id,"listing");
      if(!listing.photos?.length||itemKey(listing.url)!==itemKey(tab.url)){skipped++;continue}
      await api("photos",await cachePhotos(listing));updated++;
    }catch{skipped++}
  }
  return {message:"Карточек с фото: "+updated+(skipped?". Без обновления: "+skipped:"")};
}
async function readRegistered(run,hasSourcePlan){
  const {tabs={}}=await chrome.storage.local.get("tabs");
  for(const [key,item] of Object.entries(tabs)){
    if(!await active(run))return;
    try{
      if(item.kind==="feed"){
        if(hasSourcePlan)continue;
        if(!item.page.startsWith("https://www.facebook.com/marketplace"))continue;
        const data=await read(+key,"feed");if(data.page!==item.page)continue;
        await api("source",{run,url:item.page,items:data.items});
      }else{
        const data=await read(+key,"read",item);
        const route={channel:item.channel,thread:item.thread};
        const result=await api("messages",{...route,...data,run,canDeliver:true});
        if(result.candidate?.id){
          let verified=false;
          try{verified=(await read(+key,"dispatch",{...item,run,draft:result.candidate})).verified===true}
          finally{await api("receipt",{...route,id:result.candidate.id,verified})}
        }
      }
    }catch(e){await chrome.storage.local.set({["error"+key]:e.message});continue}
    await chrome.storage.local.remove("error"+key);
  }
}
async function withTab(url,run){
  const tab=await chrome.tabs.create({url,active:false});
  try{
    for(let i=0;i<50;i++){
      const current=await chrome.tabs.get(tab.id);
      if(current.status==="complete"){await new Promise(r=>setTimeout(r,350));return await run(tab.id)}
      await new Promise(r=>setTimeout(r,200));
    }
    throw Error("Страница не загрузилась");
  }finally{await chrome.tabs.remove(tab.id).catch(()=>{})}
}
async function scan(job){
  const checked=new Set(), known=job.knownChats||{};
  const expected=new Set([...Object.keys(known),...job.threads.map(r=>r.thread)]);
  let added=0,issues=[];
  try{
    const result=await withTab("https://www.facebook.com/marketplace/inbox/",id=>read(id,"market-scan",{catalog:Object.keys(job.listings),knownChats:known}));
    const saved=await api("market-history",{...result,run:job.run});
    added+=saved.added;
    for(const url of saved.checked){checked.add(url);expected.add(url)}
  }catch(e){issues.push(e.message)}
  for(const route of job.threads){
    if(!await active(job.run))return;
    if(checked.has(route.thread))continue;
    try{
      const data=await withTab(route.thread,id=>read(id,"read",{channel:"messenger",identity:route.thread}));
      if(!data.messages.length)continue;
      const result=await api("messages",{...route,channel:"messenger",...data,run:job.run});added+=result.count;checked.add(route.thread);
    }catch(e){issues.push(e.message)}
  }
  const missing=[...expected].filter(key=>!checked.has(key)).map(key=>known[key]?.seller||key);
  const detail=[missing.length?"Не удалось прочитать: "+missing.join(", "):"",...issues.slice(0,1)].filter(Boolean).join(". ");
  await api("refresh-done",{id:job.id,state:missing.length||issues.length?"partial":"done",checked:checked.size,total:expected.size,added,detail});
}
async function fallbackWhatsApp(id){
  const plan=await api("wa-web-plan",{id});
  if(!plan.phones?.length)return;
  const tabs=await chrome.tabs.query({url:"https://web.whatsapp.com/*",active:false});
  for(const tab of tabs){
    const data=await read(tab.id,"wa-history",{phones:plan.phones}).catch(()=>null);
    if(data?.items.length){await api("wa-web-history",{id,items:data.items});return}
  }
}
async function sendManual(route,run){
  if(!await active(run))return;
  const market=route.thread.startsWith("https://www.facebook.com/marketplace/")||route.thread.includes("/groups/");
  const wa=route.channel==="whatsapp";
  const url=market?"https://www.facebook.com/marketplace/inbox/":wa?"https://web.whatsapp.com/send?phone="+encodeURIComponent(route.thread):route.thread;
  await withTab(url,async id=>{
    let opts;
    if(market){
      const result=await read(id,"market-scan",{catalog:[route.thread],target:route.thread});
      if(!result.target)return;
      opts={...route,market:true};
    }else{
      let p;
      for(let i=0;i<15;i++){
        try{p=await read(id,"page");if(p)break}catch{}
        await new Promise(r=>setTimeout(r,450));
      }
      if(!p||(wa?p.thread.replace(/\D/g,"")!==route.thread:p.thread!==route.thread))return;
      opts={...p,...route};
    }
    const draft=await api("manual-lease",{...route,run});if(!draft.id)return;
    let verified=false;
    try{verified=(await read(id,"dispatch",{...opts,run,draft})).verified===true}
    finally{await api("receipt",{...route,id:draft.id,verified})}
  });
}
let running;
function tick(){
  if(running)return running;
  running=(async()=>{
    const plan=await api("refresh-plan",{version:2});
    if(plan.stopped||!plan.run)return;
    await readRegistered(plan.run,plan.searchVersion==="2");
    for(const route of (await api("manual-routes",{run:plan.run})).routes)await sendManual(route,plan.run).catch(()=>{});
    if(plan.id){await scan(plan);await fallbackWhatsApp(plan.id)}
    if(!await active(plan.run))return;
    const src=await api("source-plan",{run:plan.run});
    if(src.url){
      let items=[],failed=[],error="";
      try{
        if(new URL(src.url).origin!=="https://www.facebook.com")throw Error("Нужен источник Facebook");
        const visible=await withTab(src.browse_url||src.url,id=>read(id,"source-page",src));
        for(const preview of visible){
          if(items.length+failed.length>=8 || !await active(plan.run))break;
          if(!/^https:\/\/www\.facebook\.com\/marketplace\/item\/\d+\/?$/.test(preview.url))continue;
          const grant=await api("reserve-listing",{run:plan.run,url:preview.url});
          if(grant.full)break;
          if(!grant.open)continue;
          if(items.length)await new Promise(resolve=>setTimeout(resolve,3000));
          if(!await active(plan.run))break;
          try{
          const detail=await withTab(preview.url,async id=>{
            const item=await read(id,"listing");
            if(item.url.replace(/\/$/,"")!==preview.url.replace(/\/$/,""))throw Error("Объявление недоступно");
            return cachePhotos(item);
          });
          // Store each gallery separately to keep the bridge request bounded.
          await api("listing",{...detail,run:plan.run});
          items.push({...detail,photos:detail.photos?.map(p=>({url:p.url,source:p.source}))});
          }catch(e){failed.push(preview.url);error=e.message;break}
        }
      }catch(e){error=e.message}
      await api("source-result",{run:plan.run,url:src.url,items,failed,error});
    }
  })().finally(()=>running=null);
  return running;
}
chrome.alarms.create("read",{periodInMinutes:1});
chrome.alarms.onAlarm.addListener(a=>{if(a.name==="read")tick().catch(()=>{})});
chrome.tabs.onRemoved.addListener(async id=>{const {tabs={}}=await chrome.storage.local.get("tabs");delete tabs[id];await chrome.storage.local.set({tabs})});
chrome.runtime.onMessage.addListener((m,s,reply)=>{
  if(s.id!==chrome.runtime.id)return;
  if(s.tab){
    if(m.op==="send-permit"){
      if(!/^(https:\/\/www\.facebook\.com\/|https:\/\/www\.messenger\.com\/|https:\/\/web\.whatsapp\.com\/)/.test(s.url||""))return;
      api("send-permit",m.permit).then(reply,()=>reply({allowed:false}));return true;
    }
    if(m.op!=="wake"||!s.url?.startsWith("http://127.0.0.1:8766/"))return;
    tick().then(()=>reply({ok:true}),()=>reply({ok:false}));return true;
  }
  (async()=>{
    if(m.op==="token"){await chrome.storage.local.set({token:m.token});return api("catalog",{})}
    if(m.op==="catalog")return api("catalog",{});
    const {tabs={}}=await chrome.storage.local.get("tabs");
    if(m.op==="listing")return api("listing",await cachePhotos(await read(m.tab,"listing")));
    if(m.op==="photos")return openPhotos();
    if(m.op==="off"){delete tabs[m.tab];await chrome.storage.local.set({tabs});return {}}
    if(m.op==="feed"){const d=await read(m.tab,"feed");tabs[m.tab]={kind:"feed",page:d.page};await chrome.storage.local.set({tabs});return api("source",{url:d.page,items:d.items})}
    if(m.op==="bind"){
      const p=await read(m.tab,"page");const r=await api("bind",{channel:p.channel,thread:p.thread,villa:m.villa});
      tabs[m.tab]={kind:"chat",...p,thread:r.thread,dayFirst:m.dayFirst,offset:m.offset};
      await chrome.storage.local.set({tabs});await tick();return {};
    }
    throw Error("Неизвестное действие");
  })().then(ok=>reply({ok}),e=>reply({error:e.message}));return true;
});
