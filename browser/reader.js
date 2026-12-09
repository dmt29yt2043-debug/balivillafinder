/* Passive reader. No input, click, navigation, or message composer access. */
"use strict";
const textOf=n=>(n?.innerText||n?.textContent||"").trim();
const clean=s=>String(s||"").replace(/\u200e|\u200f/g,"").trim();
function page(){
  const url=new URL(location.href);url.search="";url.hash="";
  const wa=location.hostname==="web.whatsapp.com";
  const head=wa?document.querySelector("#main header [title]"):null;
  const header=clean(head?.title||"");
  const thread=wa?header:url.toString();
  if(wa&&!header)throw Error("Откройте на экране нужный чат WhatsApp");
  if(!wa&&!/\/(?:messages\/(?:e2ee\/)?t|t|e2ee\/t)\/[^/]+/.test(url.pathname))
    throw Error("Для переписки откройте отдельную страницу диалога Messenger");
  return {channel:wa?"whatsapp":"messenger",thread,identity:thread};
}
function isoWA(s,dayFirst,offset){
  const m=clean(s).match(/\[(\d{1,2}):(\d{2})(?::(\d{2}))?\s*(AM|PM)?,\s*(\d{1,4})[./-](\d{1,2})[./-](\d{2,4})\]/i);
  if(!m)return null;
  let h=Number(m[1]);if(m[4])h=h%12+(m[4].toUpperCase()==="PM"?12:0);
  let y,mo,d;
  if(m[5].length===4){y=m[5];mo=m[6];d=m[7]}else{y=m[7].length===2?"20"+m[7]:m[7];mo=dayFirst?m[6]:m[5];d=dayFirst?m[5]:m[6]}
  if(+mo>12||+d>31||h>23)return null;
  const iso=y+"-"+String(mo).padStart(2,"0")+"-"+String(d).padStart(2,"0")+"T"+String(h).padStart(2,"0")+":"+m[2]+":"+(m[3]||"00")+offset;
  return Number.isFinite(Date.parse(iso))?iso:null;
}
function stampFB(row){
  const time=row.querySelector("time[datetime],abbr[data-utime],[data-timestamp]");
  let value=time?.getAttribute("datetime")||time?.getAttribute("data-utime")||time?.getAttribute("data-timestamp");
  if(value&&/^\d+$/.test(value))return new Date(Number(value)*(value.length<12?1000:1)).toISOString();
  if(value&&Number.isFinite(Date.parse(value)))return new Date(value).toISOString();
  return null;
}
const observed=new Map();
function scrape(opts){
  const p=page();if(p.identity!==opts.identity)throw Error("Открыта другая переписка");
  const out=[];let skipped=0;
  if(p.channel==="whatsapp"){
    for(const n of document.querySelectorAll("#main [data-pre-plain-text]")){
      const row=n.closest("[data-id]");const id=row?.getAttribute("data-id");
      const direction=(id||"").startsWith("true_")?"out":(id||"").startsWith("false_")?"in":"unknown";
      const stamp=isoWA(n.getAttribute("data-pre-plain-text"),opts.dayFirst,opts.offset);
      const body=textOf(n.querySelector(".selectable-text")||n);if(!body)continue;
      if(!stamp){skipped++;continue}
      out.push({external_id:id||undefined,direction,stamp,body});
    }
  }else{
    const visible=[];
    for(const row of document.querySelectorAll('[role="main"] [role="row"],[role="grid"] [role="row"]')){
      const body=textOf(row);if(!body||body.length>9000)continue;
      const stamp=stampFB(row);
      const label=[row.getAttribute("aria-label"),...Array.from(row.querySelectorAll("[aria-label]"),n=>n.getAttribute("aria-label")).slice(0,5)].join(" ");
      const direction=/you (?:sent|replied)|вы отправили|ваше сообщение/i.test(label)?"out":/sent by|отправитель|message from/i.test(label)?"in":"unknown";
      visible.push({external_id:row.getAttribute("data-message-id")||undefined,direction,stamp,body});
    }
    const key=m=>m.external_id||m.direction+"|"+m.body;
    const prev=observed.get(opts.identity);
    const anchor=prev?visible.findIndex(m=>key(m)===prev.last):-1;
    const now=new Date();
    const fresh=prev && now-prev.checked<120000 && prev.day===now.toDateString();
    for(const [i,m] of visible.entries()){
      if(m.stamp){out.push(m);continue}
      // Only append after a uniquely observed tail in consecutive snapshots.
      // Unknown directions remain journal-only; never timestamp existing history as new.
      if(fresh&&anchor>=0&&i>anchor&&visible.filter(x=>key(x)===prev.last).length===1){
        out.push({...m,stamp:now.toISOString(),external_id:m.external_id||("observer:"+prev.checked+":"+i),observed:true});
      }else skipped++;
    }
    if(visible.length)observed.set(opts.identity,{last:key(visible[visible.length-1]),checked:+now,day:now.toDateString()});
  }
  return {messages:out,status:out.length+" реплик; "+skipped+" без точного времени"};
}
function photoLinks(images){
  const seen=new Set(), photos=[];
  for(const img of images){
    const src=img.currentSrc||img.src;
    if(!src)continue;
    const u=new URL(src,location.href);
    if(u.protocol!=="https:"||!u.hostname.endsWith(".fbcdn.net")||seen.has(u.pathname))continue;
    seen.add(u.pathname);photos.push({url:u.href,source:location.origin+location.pathname});
    if(photos.length===12)break;
  }
  return photos;
}
function listing(){
  if(!/\/(?:marketplace\/item\/\d+|groups\/[^/]+\/(?:posts|permalink)\/\d+|share\/(?:p\/)?[^/]+)/.test(location.pathname))throw Error("Откройте отдельное объявление");
  const main=document.querySelector('[role="main"]')||document.querySelector("main");
  const heading=main?.querySelector("h1");
  const title=textOf(heading)||document.title;
  const panel=location.pathname.startsWith("/marketplace/")?heading?.parentElement?.parentElement:main;
  const note=textOf(panel).split(/\n\s*(?:Реклама|Sponsored|Информация о продавце|Seller information|Рекомендуем также)\s*\n/i)[0].slice(0,5500);
  if(!note||!title||/^Facebook$/i.test(title))throw Error("Текст объявления пока не загрузился");
  const beds=note.match(/(?:^|\n)\s*(\d+)\s*(?:спальн\S*|bedrooms?)\b/iu)||note.match(/(\d+)\s*спальн/iu);
  const phoneLink=note.match(/wa\.me\/\+?(62\d{8,15})/i);
  const phone=note.match(/(?:WhatsApp|WA|contact|phone|телефон)[^\n\d]{0,16}(\+?62[\d ()-]{8,19}\d)/i);
  const buttons=[...document.querySelectorAll('button[aria-label],[role="button"][aria-label]')];
  const gallery=buttons.filter(b=>/^(?:смотреть фото|view photo|lihat foto)\s+\d+$/i.test(b.getAttribute("aria-label")));
  const photos=photoLinks(gallery.flatMap(b=>Array.from(b.querySelectorAll("img"))));
  if(!photos.length&&!location.pathname.startsWith("/marketplace/")){
    const posts=document.querySelectorAll('[role="dialog"][aria-labelledby],[role="main"] [role="article"]');
    const current=[...posts].filter(p=>p.querySelector('a[href*="/commerce/listing/"][href*="media_id="] img'));
    if(current.length===1)photos.push(...photoLinks(current[0].querySelectorAll('a[href*="/commerce/listing/"][href*="media_id="] img')));
  }
  return {url:location.origin+location.pathname,title,note,beds:beds?.[1]||"",phone:phone?.[1]||phoneLink?.[1]||"",photos};
}
function listings(){
  const seen=new Map();
  for(const a of document.querySelectorAll('a[href*="/marketplace/item/"],a[href*="/posts/"],a[href*="/permalink/"]')){
    const u=new URL(a.href);
    if(u.hostname!=="www.facebook.com")continue;
    const note=textOf(a.closest('[role="article"]')||a).slice(0,2400);
    if(!note||!u.pathname)continue;
    const photos=photoLinks(a.querySelectorAll("img")).map(p=>({...p,source:u.origin+u.pathname}));
    seen.set(u.origin+u.pathname,{url:u.origin+u.pathname,title:note.split("\n")[0],note,photos});
    if(seen.size===15)break;
  }
  return [...seen.values()];
}
async function readVisibleWhatsApp(phones){
  const list=document.querySelector("#pane-side");
  if(!list||!document.hidden)return {items:[]};
  const allowed=new Set(phones), collected=new Set(),items=[];
  const digits=t=>/^\+?[\d ()–-]+$/.test(t)?t.replace(/\D/g,""):"";
  const ready=()=>document.hidden&&!document.querySelector('#main footer [contenteditable=true]')?.textContent.trim();
  const parts=new Intl.DateTimeFormat(document.documentElement.lang||navigator.language).formatToParts(new Date(2026,10,25));
  const dayFirst=parts.findIndex(p=>p.type==="day")<parts.findIndex(p=>p.type==="month");
  const delta=-new Date().getTimezoneOffset(),pad=n=>String(n).padStart(2,"0");
  const offset=(delta<0?"-":"+")+pad(Math.floor(Math.abs(delta)/60))+":"+pad(Math.abs(delta)%60);
  const top=list.scrollTop;
  try{
    for(let screen=0;screen<24&&ready();screen++){
      const titles=[...list.querySelectorAll('[title]')].filter(n=>allowed.has(digits(n.title)));
      for(const n of titles){
        const phone=digits(n.title);
        if(collected.has(phone)||!n.isConnected||!ready())continue;
        const row=n.closest('[role=row],[role=listitem],[role=button]');if(!row)continue;
        row.click();
        for(let i=0;i<12&&ready();i++){
          await new Promise(r=>setTimeout(r,140));
          let cur;try{cur=page()}catch{continue}
          if(digits(cur.identity)!==phone)continue;
          const data=scrape({identity:cur.identity,dayFirst,offset});
          const messages=[];
          for(const m of data.messages){
            const id=(m.external_id||"").match(/^(?:true|false)_(\d+)@(?:c\.us|s\.whatsapp\.net)_([a-zA-Z0-9-]+)$/);
            if(id&&id[1]===phone)messages.push({...m,external_id:"wa:"+id[2]});
          }
          if(!messages.length)continue;
          items.push({phone,messages});collected.add(phone);break;
        }
      }
      if(list.scrollHeight<=list.scrollTop+list.clientHeight+2||!ready())break;
      const previous=list.scrollTop;list.scrollTop+=Math.max(1,list.clientHeight-40);
      if(list.scrollTop===previous)break;
      await new Promise(r=>setTimeout(r,140));
    }
  }finally{if(document.hidden)list.scrollTop=top}
  return {items};
}
chrome.runtime.onMessage.addListener((m,s,reply)=>{
  try{
    if(m.op==="wa-history"&&s.id===chrome.runtime.id&&location.hostname==="web.whatsapp.com"){
      readVisibleWhatsApp(m.opts.phones).then(ok=>reply({ok}),e=>reply({error:e.message}));return true;
    }
    if(m.op==="page")reply({ok:page()});
    else if(m.op==="read")reply({ok:scrape(m.opts)});
    else if(m.op==="listing")reply({ok:listing()});
    else if(m.op==="feed")reply({ok:{page:location.origin+location.pathname,items:listings()}});
    else if(m.op==="source-page"){
      if(location.hostname!=="www.facebook.com" || !document.querySelector('[role="main"],main') ||
          /\/(?:login|checkpoint)\b/.test(location.pathname))throw Error("Для чтения страницы нужен вход в Facebook");
      const requested=new URL(m.opts.url);
      const item=/\/(?:marketplace\/item\/\d+|groups\/[^/]+\/(?:posts|permalink)\/\d+)/.test(location.pathname);
      const tidy=s=>s.replace(/^\/marketplace\/\d+\/search(?=\/|$)/,"/marketplace/search").replace(/\/$/,"");
      if(!(requested.pathname.startsWith("/share/")&&item) && (tidy(requested.pathname)!==tidy(location.pathname) ||
          [...requested.searchParams].some(([k,v])=>new URL(location.href).searchParams.get(k)!==v)))
        throw Error("Facebook открыл другую страницу");
      const items=item?[listing()]:listings();
      if(item&&(!items[0].note||!items[0].title||/^(?:\(\d+\) )?Facebook$/i.test(items[0].title)))throw Error("Текст объявления пока недоступен");
      if(!items.length)throw Error("На странице пока не видно карточек объявлений");
      reply({ok:items});
    }
  }catch(e){reply({error:e.message})}
});

