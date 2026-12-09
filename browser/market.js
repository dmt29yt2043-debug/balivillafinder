"use strict";
function marketKey(href){
  try{
    const u=new URL(href);
    if(u.hostname!=="www.facebook.com")return "";
    const p=u.pathname.replace("/similar_items/","/item/").replace(/\/?$/,"/");
    return /^\/(?:marketplace\/item\/\d+|groups\/[^/]+\/(?:permalink|posts)\/\d+)\/$/.test(p)?u.origin+p:"";
  }catch{return ""}
}
function marketContexts(){
  const contexts=[];
  for(const log of document.querySelectorAll('[role=log]')){
    let banner=null;
    for(let root=log.parentElement;root&&root!==document.body;root=root.parentElement){
      if(root.querySelectorAll('[role=log]').length!==1)break;
      banner=banner||[...root.querySelectorAll('a[href]')].find(a=>!log.contains(a)&&marketKey(a.href)&&(/messenger_banner/.test(a.href)||/^Marketplace/i.test(a.innerText||a.ariaLabel||"")));
      if(banner&&root.querySelector('[contenteditable=true][role=textbox]')){
        contexts.push({log,root,url:marketKey(banner.href)});break;
      }
    }
  }
  return contexts;
}
function marketContext(url){return marketContexts().find(c=>c.url===marketKey(url)&&c.root.getClientRects().length)}
function chatTitle(log){
  const label=log.getAttribute("aria-label")||"";
  const separator=label.lastIndexOf(" · ");
  return separator<0?"":label.slice(separator+3).replace(/["»”]$/,"").trim();
}
function datedLabels(log){
  return [...log.querySelectorAll('[role=article]')].map(a=>
    [a,...a.querySelectorAll('[aria-label]')].map(n=>n.getAttribute('aria-label')).find(s=>/^В .+, от /s.test(s||""))).filter(Boolean);
}
function marketRoster(known){
  const rows=[];
  for(const el of document.querySelectorAll('[role=main] [role=button],main [role=button]')){
    const lines=el.innerText.split("\n").map(s=>s.trim()).filter(Boolean);
    const seller=lines[0],explicit=lines[1]?.startsWith("·"),title=explicit?lines[1].slice(1).trim():"";
    const matches=Object.entries(known).filter(([,c])=>c.seller===seller&&(!explicit||c.title===title));
    if(matches.length===1){rows.push({el,seller,title:matches[0][1].title,url:matches[0][0]});continue}
    if(explicit&&/\b(beds?|bedrooms?|villa|house|kamar|KT|private room|rumah)\b/i.test(title))rows.push({el,seller,title,url:""});
  }
  return rows;
}
const later=ms=>new Promise(resolve=>setTimeout(resolve,ms));
async function revealMarket(row){
  const ready=()=>marketContexts().some(c=>(row.url?c.url===row.url:chatTitle(c.log)===row.title)&&datedLabels(c.log).length);
  if(ready())return true;
  const buttons=()=>[...document.querySelectorAll('[role=button],button')].filter(b=>b.getClientRects().length);
  const minimized=buttons().find(b=>/Открыть чат|Open chat/i.test(b.ariaLabel||"")&&(b.ariaLabel||"").endsWith(" · "+row.title+'"'));
  const wait=async()=>{for(let i=0;i<15;i++){if(ready())return true;await later(150)}return false};
  if(minimized){minimized.click();if(await wait())return true}
  if(row.el?.isConnected){row.el.click();if(await wait())return true}
  const more=buttons().find(b=>/Ещё\s*\+?\d+\s*чат|more chats/i.test(b.ariaLabel||b.innerText||""));
  if(!more||!row.title)return false;
  more.click();await later(200);
  const item=buttons().find(b=>(b.innerText||"").trim().endsWith(" · "+row.title)&&!(b.ariaLabel||"").includes("Закрыть"));
  if(!item){if(more.getAttribute("aria-expanded")==="true")more.click();return false}
  item.click();return wait();
}
chrome.runtime.onMessage.addListener((m,s,reply)=>{
  if(s.id!==chrome.runtime.id||!location.pathname.startsWith("/marketplace/inbox")||m.op!=="market-scan")return;
  (async()=>{
    const capture=new Map(), catalog=new Set(m.opts.catalog),known=m.opts.knownChats||{};
    let roster=[];
    for(let i=0;i<25;i++){roster=marketRoster(known);if(roster.length)break;await later(200)}
    const collect=()=>{
      for(const c of marketContexts()){
        if(!catalog.has(c.url))continue;
        const labels=datedLabels(c.log),old=capture.get(c.url);
        if(!labels.length||old&&old.labels.length>labels.length)continue;
        const title=chatTitle(c.log);
        const candidates=roster.filter(r=>r.url===c.url||(!r.url&&r.title===title));
        const seller=known[c.url]?.seller||(candidates.length===1?candidates[0].seller:"");
        capture.set(c.url,{url:c.url,labels,title,seller});
      }
      // An unavailable listing sometimes loses its banner. Verify the visible
      // chat title and a distinct message already recorded for this exact listing.
      for(const log of document.querySelectorAll('[role=log]')){
        const title=chatTitle(log), labels=datedLabels(log);
        const matches=Object.entries(known).filter(([,c])=>c.title===title&&c.anchors?.some(body=>labels.some(l=>l.endsWith(": "+body))));
        if(matches.length!==1)continue;
        const [url,c]=matches[0];
        if(!capture.has(url)||capture.get(url).labels.length<labels.length)capture.set(url,{url,labels,title,seller:c.seller});
      }
    };
    collect();
    const rows=[...roster,...Object.entries(known).filter(([url,c])=>c.title&&!roster.some(r=>r.url===url)).map(([url,c])=>({...c,url}))];
    for(const row of rows){
      if(m.opts.target&&marketContext(m.opts.target))break;
      if(row.url&&capture.has(row.url))continue;
      await revealMarket(row);collect();
    }
    if(!roster.length&&!capture.size)throw Error("Во входящих Marketplace не удалось прочитать список диалогов по жилью.");
    const d=new Date(),offset=-d.getTimezoneOffset(),pad=n=>String(n).padStart(2,"0");
    const stamp=d.getFullYear()+"-"+pad(d.getMonth()+1)+"-"+pad(d.getDate())+"T"+pad(d.getHours())+":"+pad(d.getMinutes())+":00"+(offset<0?"-":"+")+pad(Math.floor(Math.abs(offset)/60))+":"+pad(Math.abs(offset)%60);
    return {items:[...capture.values()],stamp,target:!!(m.opts.target&&marketContext(m.opts.target))};
  })().then(ok=>reply({ok}),e=>reply({error:e.message}));return true;
});
