/* Invoked only for one separately armed draft from the authenticated local bridge. */
"use strict";
async function dispatchApproved(opts){
  const check=()=>opts.market ? !!marketContext(opts.thread) : page().identity===opts.identity;
  if(!check()||!opts.draft?.id||!opts.draft.body)return {verified:false};
  const wa=opts.channel==="whatsapp";
  const root=opts.market?marketContext(opts.thread).root:wa?document.querySelector("#main"):document.querySelector('[role="main"]');
  if(!root)return {verified:false};
  const editors=root.querySelectorAll(wa?'footer [contenteditable="true"][role="textbox"]':'[contenteditable="true"][role="textbox"][aria-label]');
  if(editors.length!==1)return {verified:false};
  const editor=editors[0];
  if(!wa&&!/message|сообщени|написать/i.test(editor.getAttribute("aria-label")||""))return {verified:false};
  if((editor.textContent||"").trim())return {verified:false};
  const body=opts.draft.body.trim();
  const outgoing=()=>{
    const rows=wa?root.querySelectorAll('[data-id^="true_"] .selectable-text'):root.querySelectorAll(opts.market?'[role="article"]':'[role="row"]');
    return [...rows].filter(row=>{
      if(opts.market){const msg=[row,...row.querySelectorAll("[aria-label]")].map(n=>n.getAttribute("aria-label")||"").find(s=>/^В .+, от Вы: /s.test(s));return msg?.replace(/^В .+, от Вы: /s,"").trim()===body}
      if(!wa&&!/you sent|вы отправили|your message/i.test(row.getAttribute("aria-label")||""))return false;
      return (row.innerText||"").split("\n").some(line=>line.trim()===body)||row.innerText.trim()===body;
    }).length;
  };
  const before=outgoing();
  editor.focus();
  if(!document.execCommand("insertText",false,body))return {verified:false};
  await new Promise(resolve=>setTimeout(resolve,150));
  if(!check()||editor.innerText.trim()!==body)return {verified:false};
  const scope=wa?root.querySelector("footer"):root;
  const controls=[...scope.querySelectorAll('button,[role="button"]')].filter(n=>{
    const label=(n.getAttribute("aria-label")||n.title||"").trim();
    return /^(send|send message|отправить|отправить сообщение|отправить.*enter|send.*enter)$/i.test(label)&&n.getClientRects().length;
  });
  if(controls.length!==1)return {verified:false};
  const permit=await chrome.runtime.sendMessage({op:"send-permit",permit:{
    run:opts.run,id:opts.draft.id,channel:opts.channel,thread:opts.thread
  }});
  if(!permit?.allowed||!check()||!controls[0].isConnected||editor.innerText.trim()!==body)return {verified:false};
  controls[0].click();
  for(let i=0;i<12;i++){
    await new Promise(resolve=>setTimeout(resolve,300));
    if(!check())return {verified:false};
    if(outgoing()>before)return {verified:true};
  }
  return {verified:false};
}
chrome.runtime.onMessage.addListener((m,s,reply)=>{
  if(m.op!=="dispatch"||s.id!==chrome.runtime.id)return;
  dispatchApproved(m.opts).then(ok=>reply({ok}),()=>reply({ok:{verified:false}}));return true;
});
