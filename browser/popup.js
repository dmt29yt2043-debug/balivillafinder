const $=s=>document.querySelector(s);
async function call(op,extra={}){
  const [tab]=await chrome.tabs.query({active:true,currentWindow:true});
  const r=await chrome.runtime.sendMessage({op,tab:tab.id,...extra});if(r.error)throw Error(r.error);
  if(r.ok.villas)$("#villa").replaceChildren(...r.ok.villas.map(v=>new Option(v.title,v.id)));
  return r.ok;
}
for(const id of ["save","listing","photos","feed","bind","off"])$("#"+id).onclick=async()=>{
  try{
    const result=await call(id==="save"?"token":id,{token:$("#key").value,villa:$("#villa").value,dayFirst:$("#date").value==="day",offset:$("#tz").value});
    $("#msg").textContent=result.message||"Готово";$("#key").value="";
  }catch(e){$("#msg").textContent=e.message}
};
call("catalog").catch(e=>$("#msg").textContent=e.message);
chrome.tabs.query({active:true,currentWindow:true}).then(async ([t])=>{
  const k="error"+t.id;const d=await chrome.storage.local.get(k);if(d[k])$("#msg").textContent=d[k];
});
