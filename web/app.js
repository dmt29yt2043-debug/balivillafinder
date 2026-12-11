"use strict";
const el=(tag,attrs={},...children)=>{
  const n=document.createElement(tag);
  for(const [k,v] of Object.entries(attrs)){
    if(k.startsWith("on"))n.addEventListener(k.slice(2),v);
    else if(k==="class")n.className=v;
    else if(k==="checked"||k==="disabled")n[k]=!!v;
    else if(v!==undefined)n.setAttribute(k,v);
  }
  n.append(...children.flat().filter(x=>x!==null&&x!==undefined).map(x=>x instanceof Node?x:document.createTextNode(String(x))));
  return n;
};
const $=s=>document.querySelector(s);
const btn=(label,click,cls)=>el("button",{type:"button",onclick:click,class:cls||""},label);
const box=(cls,...x)=>el("div",{class:cls},...x);
const title=t=>el("h2",{},t);
const muted=t=>el("p",{class:"sub"},t);
const empty=t=>el("p",{class:"empty"},t);
const link=(url,label)=>/^https?:\/\//i.test(url||"")?el("a",{href:url,target:"_blank",rel:"noreferrer"},label):null;
function messageText(body){
  const text=String(body??""),parts=[];
  let start=0;
  for(const match of text.matchAll(/https?:\/\/[^\s<>"«»]+/gi)){
    const raw=match[0].replace(/[.,;:!?…\])}]+$/u,"");
    const url=SearchArea.parse(raw).url;
    if(!url)continue;
    parts.push(text.slice(start,match.index),link(url,raw));
    start=match.index+raw.length;
  }
  return [...parts,text.slice(start)];
}
const flag=(t,c)=>el("span",{class:"flag "+(c||"")},t);
const day=s=>String(s||"").replace("T"," ").slice(0,16);
const publishedFormatter=new Intl.DateTimeFormat("ru-RU",{day:"numeric",month:"short",timeZone:"UTC"});
function shortPublished(value){
  if(!value)return "";
  const date=new Date(value);
  return Number.isNaN(date.getTime())?"":publishedFormatter.format(date).replace(/\.$/,"");
}
const states={unsuitable:"Не подошла",unknown:"Доступность неизвестна",available:"Свободна",unavailable:"Недоступна",offered:"На согласовании",reserved:"Резерв",recorded:"Резерв в Google",calendar_pending:"Проверяем календарь",revoked:"Отменено",cancelled:"Отменено",declined:"Просмотр отклонён",reschedule:"Ищем другое время",conflict:"Конфликт",waiting:"Ждём ответа",none:"",draft:"Черновик",superseded:"Устарел",confirmed_existing:"Согласовано ранее"};
const reviewLabels={new:"Новые",yearly:"Yearly",thinking:"Подумать",contacted:"Переписка",agreed:"Просмотр",verify:"Уточняется",rejected:"Отклонены",excluded:"Вне условий"};
states.rented="Уже сдана";
function isRented(v){return v.available==="unavailable"&&v.next_step===states.rented}
function agreedViewing(v){return v&&!v.closed&&(v.agreed_start||v.manual_viewing||["confirmed","confirmed_existing"].includes(v.visit))}
function viewingBadge(v){return agreedViewing(v)?flag("Просмотр согласован","green"):null}
let catalogScope="all", catalogDecision="all";
const sections=[
  ["Подбор",shortlist,"Карточки по этапам отбора","M21 12a9 9 0 1 1-18 0 9 9 0 0 1 18 0Z","m16.5 7.5-3 6-6 3 3-6 6-3Z"],
  ["Задания",tasks,"Условия поиска и источники","M3 6h5m4 0h9M3 12h11m4 0h3M3 18h3m4 0h11","M8 3v6m8 0v6m-8 0v6"],
  ["Избранное",favorites,"Виллы, отмеченные сердечком","M12 21l-8-8C-1 7 6 1 11 6l1 1 1-1c5-5 12 1 7 7z","M16 7.5q2-1 2.5 1"],
  ["Предложения",offers,"Свободные виллы и варианты от агентов","M2 11l8-7 8 7M5 10v10h6m4-13V4h2v5","M14 17l3 3 5-6"],
  ["Обзор",overview,"Сводка поиска и ближайшие просмотры","M3 19h18M5 15v-4m6 4V6m6 9V9","M3 5l5-2"],
  ["Вся база",villas,"Все сохранённые виллы","M3 8h18v12H3zM2 4h20v4H2z","M9 12h6"],
  ["Вся переписка",conversations,"Сообщения по всем виллам","M3 3h14v11H8l-5 4zM10 17v2h6l5 3V9h-2","M6.5 7h7m-7 3h4"],
  ["Просмотры",slots,"Календарь встреч и согласование времени","M3 5h18v16H3zM7 3v4m10-4v4M3 10h18","M8 15l2 2 5-4"],
  ["Подключения",settings,"Подключённые сервисы","M6 3v5m5-5v5M4 8h9v2a4.5 4.5 0 0 1-9 0zM8.5 15v2a4 4 0 0 0 4 4H16","M16 18h2a2 2 0 0 0 2-2v-3"]
];
const mode=document.documentElement.dataset.mode==="demo"?"demo":"work";
let tab=({"#overview":"Обзор","#tasks":"Задания","#sources":"Задания","#villas":"Вся база","#visits":"Просмотры","#available":"Предложения","#offers":"Предложения","#chat":"Вся переписка"}[location.hash]||"Подбор"), s, query="", availability="all";
function notice(t){$("#feedback").textContent=t}
async function req(path,opt){
  const r=await fetch(path,opt);
  if([502,503,504].includes(r.status))throw Error("Нет связи с Mac. Подключение восстановится, когда компьютер будет в сети.");
  const data=await r.json();if(!r.ok)throw Error(data.error||"Ошибка запроса");return data;
}
async function action(cmd,data={},refresh=true){
  try {
    const result=await req("/api/action",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({mode,action:cmd,data})});
    if(cmd==="search-review"&&data.choice==="contact"){
      notice(result.state==="sent"?"Сообщение отправлено":"Запрос принят. Статус отправки виден во вкладке «Уточняется».");
    }else if(cmd!=="refresh-status")notice("Сохранено");
    if(refresh)await load();return result;
  }catch(e){notice(e.message);throw e}
}
function go(to){
  tab=to;notice("");
  if(s.compact&&to!=="Подбор"){
    $("#view").replaceChildren(muted("Загружаем…"));
    renderNavigation();
    load().catch(e=>notice(e.message));return;
  }
  render();
  if(["Предложения","Вся переписка","Задания"].includes(to))load().catch(e=>notice(e.message));
}
let statusSequence=0,appliedStatus=0,latestLoad=0;
let shortlistTag="";
let villasById=new Map();
async function load({unchanged=false}={}){
  const seq=++statusSequence;latestLoad=seq;
  const compact=mode==="work"&&location.protocol==="https:"&&tab==="Подбор";
  const path="/api/state?mode="+mode+(compact?"&view=shortlist":"");
  let data,etag;
  if(compact){
    const result=await fetch(path,{headers:unchanged&&s?.compact&&shortlistTag?{"If-None-Match":shortlistTag}:{}});
    if(result.status===304)return;
    if([502,503,504].includes(result.status))throw Error("Нет связи с Mac. Подключение восстановится, когда компьютер будет в сети.");
    data=await result.json();
    if(!result.ok)throw Error(data.error||"Ошибка запроса");
    etag=result.headers.get("ETag");
  }else data=await req(path);
  if(seq!==latestLoad)return;
  shortlistTag=etag||"";
  if(s&&seq<appliedStatus){
    data.search_progress=s.search_progress;data.refresh=s.refresh;data.paused=s.paused;data.run_id=s.run_id;
  }else appliedStatus=seq;
  s=data;villasById=new Map(s.villas.map(v=>[v.id,v]));render();
}
let startRequest=false,refreshRequest=false;
function refreshPending(report){
  return ["whatsapp","messenger","telegram"].some(ch=>report?.[ch]?.state==="pending");
}
function updateChatButton(){
  const pending=refreshPending(s?.refresh);
  const standalone=s?.contact_transport==="browser"&&mode==="work";
  const busy=refreshRequest||(pending&&(standalone||!s?.paused));
  $("#refresh").setAttribute("aria-busy",String(busy));
  $("#refresh").disabled=Boolean((s?.paused&&!standalone)||busy);
}
function openSchedule(){
  const dialog=el("dialog",{class:"schedule-dialog","aria-label":"Частота обновления"});
  dialog.append(box("row",el("h2",{},"Частота обновления"),btn("Закрыть",()=>dialog.close())));
  const choices=[[0,"Вручную"],[2,"Каждые 2 минуты"],[5,"Каждые 5 минут"],[10,"Каждые 10 минут"],[15,"Каждые 15 минут"],
    [30,"Каждые 30 минут"],[60,"Каждый час"],[120,"Каждые 2 часа"],[240,"Каждые 4 часа"]];
  for(const [kind,label] of [["chats","Обновлять чаты"],["search","Искать объявления"]]){
    const select=el("select",{},choices.map(([value,name])=>el("option",{value},name)));
    const hint=el("small",{class:"sub",role:"status"});
    const show=(setting)=>{
      select.value=String(setting.minutes);
      hint.textContent=setting.next?"Следующая проверка в "+new Date(setting.next).toLocaleTimeString("ru-RU",{timeZone:"Asia/Makassar",hour:"2-digit",minute:"2-digit"})+" по Бали":"";
    };
    show(s.update_schedule[kind]);
    select.onchange=async()=>{
      select.disabled=true;
      try{s.update_schedule=await action("update-schedule",{kind,minutes:Number(select.value)},false);show(s.update_schedule[kind]);paintSchedule()}
      catch(e){show(s.update_schedule[kind]);hint.textContent=e.message}
      finally{select.disabled=false}
    };
    dialog.append(el("label",{},label,select),hint);
  }
  dialog.append(muted("Расписание работает, пока Mac включён и подключён к интернету."));
  document.body.append(dialog);dialog.onclose=()=>dialog.remove();dialog.showModal();
}
$("#schedule-button").onclick=openSchedule;
function paintSchedule(){
  const b=$("#schedule-button");b.disabled=!s?.update_schedule;b.hidden=mode==="demo";
  b.classList.toggle("scheduled",Object.values(s?.update_schedule||{}).some(v=>v.minutes>0));
}
for(const command of ["start-run","stop-run"]){
  $("#"+command).onclick=async event=>{
    event.currentTarget.disabled=true;
    if(command==="start-run"){startRequest=true;event.currentTarget.setAttribute("aria-busy","true")}
    notice(command==="start-run"?"Запускаем поиск…":"Останавливаем прогон…");
    try{
      if(command==="start-run"&&criteriaDraft){
        s.search_criteria=await action("search-criteria",criteriaDraft,false);
        criteriaDraft=null;
      }
      await action(command,{previous:s.search_progress?.run||""});
      if(command==="start-run")window.postMessage({type:"villa-panel-wake"},location.origin);
    }catch(error){notice(error.message)}finally{startRequest=false;if(s)updateRunStatus(s.search_progress)}
  };
}
function form(name,fields,onSubmit,submit="Сохранить"){
  const f=el("form",{},el("h3",{},name));
  for(const fld of fields){
    const [key,label,type="text",value="",options=[]]=fld;let input;
    if(type==="select")input=el("select",{name:key},options.map(x=>el("option",{value:x[0]},x[1])));
    else if(type==="textarea")input=el("textarea",{name:key});
    else input=el("input",{name:key,type,autocomplete:"off"});
    if(type==="checkbox")input.checked=!!value;else if(value)input.value=value;
    f.append(el("label",{class:type==="checkbox"?"check":""},label,input));
  }
  f.append(el("button",{class:"primary"},submit));
  f.onsubmit=async e=>{
    e.preventDefault();const data=Object.fromEntries(new FormData(f));
    for(const x of f.querySelectorAll("[type=checkbox]"))data[x.name]=x.checked;
    const b=f.querySelector("button");b.disabled=true;
    try{await onSubmit(data)}catch(err){notice(err.message)}finally{b.disabled=false}
  };return f;
}
const selector=()=>["villa","Вилла","select","",s.villas.map(v=>[v.id,(v.sheetrow?"№"+v.sheetrow+" · ":"")+v.title])];
function mapUrl(url){
  if(!/^https?:\/\//i.test(url||""))return false;
  try{
    const {hostname,pathname}=new URL(url);
    return hostname==="maps.app.goo.gl"||/^maps\.google\./.test(hostname)||
      /^(?:www\.)?google\.[a-z.]+$/.test(hostname)&&/^\/maps(?:\/|$)/.test(pathname)||
      hostname==="goo.gl"&&/^\/maps\//.test(pathname);
  }catch{return false}
}
function villaSource(v,pin){
  const original=v.url;
  if(original&&original!==pin&&!mapUrl(original)){
    const fb=/^https?:\/\/(?:www\.|m\.)?facebook\.com\//i.test(original);
    const a=link(original,fb?"Объявление в Facebook":"Открыть объявление");
    if(a)return a;
  }
  const gallery=v.photos?.find(photo=>photo.source&&photo.source!==pin);
  return gallery?link(gallery.source,"Фото виллы"):null;
}
const visibleOffers=()=>s.villas.filter(v=>v.viewable&&!v.offer_deferred);
const pendingOffers=()=>visibleOffers().filter(v=>v.offer_review==="pending"||v.viewing_question);
function rejectButton(v,p){
  return btn("Отклонить",()=>{
    const dlg=el("dialog",{class:"reject-dialog","aria-label":p?"Отклонить просмотр":"Отклонить предложение"});
    const note=el("textarea",{rows:3,maxlength:4000,placeholder:"Например, слишком далеко от пляжа"});
    const save=el("button",{type:"submit",class:"reject-action"},"Отклонить");
    const error=el("p",{role:"alert"}),cancel=btn("Назад",()=>dlg.close());
    const f=el("form",{},el("h2",{},p?"Отклонить просмотр?":"Отклонить предложение?"),el("p",{},v.title),
      p?muted(day(p.start)+" · Бали. Просмотр будет снят с твоего расписания."):null,
      el("label",{},"Личный комментарий (необязательно)",note),error,box("row",save,cancel));
    f.onsubmit=async e=>{
      e.preventDefault();if(save.disabled)return;save.disabled=cancel.disabled=true;
      try{await action("reject",{kind:p?"viewing":"offer",subject:p?p.id:v.id,expected:p?p.state:v.offer_review,comment:note.value});dlg.close();notice("Решение сохранено")}
      catch(err){error.textContent=err.message}finally{save.disabled=cancel.disabled=false}
    };
    dlg.append(f);document.body.append(dlg);dlg.onclose=()=>dlg.remove();dlg.showModal();note.focus();
  },"reject-action");
}
function rejectedHistory(){
  const rows=s.rejections||[];
  if(!rows.length)return null;
  return el("details",{class:"reject-history"},el("summary",{},"Отклонённые · "+rows.length),box("grid",rows.map(r=>{
    const v=s.villas.find(v=>v.id===r.villa),p=r.kind==="viewing"&&s.proposals.find(p=>p.id===r.subject);
    return box("card",flag(p?"Просмотр отклонён":"Предложение отклонено","red"),el("h3",{},v?btn(v.title,()=>openVilla(v),"villa-heading"):r.villa),
      p?muted(day(p.start)+" · Бали"):null,r.comment?el("p",{class:"reject-comment"},r.comment):null);
  })));
}
function offerButtons(v){
  return box("row",btn("Хочу посмотреть",async()=>{
    try{
      const result=await action("review-offer",{villa:v.id,choice:"accepted"});
      if(result.draft)await openVilla(s.villas.find(item=>item.id===v.id)||v,result.draft);
      else go("Просмотры");
    }catch(err){notice(err.message)}
  },"primary"),
    rejectButton(v));
}
function offers(){
  const pending=pendingOffers().sort((a,b)=>Number(!!b.viewing_question)-Number(!!a.viewing_question));
  const pendingIds=new Set(pending.map(v=>v.id));
  const available=visibleOffers().filter(v=>!pendingIds.has(v.id));
  const watch=mode==="work"?btn("Частота обновления чатов",openSchedule):null;
  const held=s.villas.filter(v=>v.viewable&&v.offer_deferred);
  const card=v=>{
    const needsReply=pendingIds.has(v.id);
    const preview=v.offer_preview;
    const think=btn(v.offer_deferred?"Вернуть в предложения":"Подумать",async()=>{
      think.disabled=true;
      try{
        const item=s.search_cards.find(c=>c.villa===v.id);
        if(item)await action("search-review",{villa:v.id,choice:v.offer_deferred?"new":"thinking"});
        else await action("review-offer",{villa:v.id,choice:v.offer_deferred?"resume":"defer"});
      }catch(err){notice(err.message)}finally{think.disabled=false}
    },"thinking-button");
    const request=btn("Договориться о просмотре",async()=>{
      try{await action("request-viewing",{villa:v.id});await openVilla(v)}catch{}
    },"primary");
    return villaTile(v,photoPair(v),box("row",flag(v.available==="available"?"Свободна":"Есть время просмотра","green"),viewingBadge(v),
      needsReply?flag(v.viewing_question?"Ждёт ответа о времени":"Предложение агента","gold"):null),
      el("h3",{},btn(v.title,()=>openVilla(v),"villa-heading")),el("p",{},[v.area,v.price].filter(Boolean).join(" · ")),
      preview?el("blockquote",{class:"offer-quote"},el("strong",{},preview.direction==="out"?"Вы":"Агент"),
        preview.state?" · "+(replyState[preview.state]||preview.state):"", " · ",messageText(preview.body)):null,
      box("row",btn("Открыть переписку",()=>openVilla(v)),villaSource(v,v.pin)),
      box("row",v.offer_deferred?null:needsReply?(v.viewing_question?rejectButton(v):offerButtons(v)):agreedViewing(v)?null:request,think));
  };
  const cards=[...pending,...available].sort((a,b)=>Number(b.available==="available")-Number(a.available==="available")).map(card);
  return [title("Предложения"),watch,cards.length?box("grid",cards):!held.length?empty("Пока нет вилл с подтверждённой доступностью или предложенным временем просмотра."):null,
    held.length?el("details",{},el("summary",{},"Подумать · "+held.length),box("grid",held.map(card))):null,rejectedHistory()];
}
function offerNotice(){
  const count=pendingOffers().length;
  return count?el("details",{class:"overview-offers"},el("summary",{},"Предложения ждут твоего решения · "+count),
    box("grid",pendingOffers().map(v=>box("card",el("h3",{},btn(v.title,()=>openVilla(v),"villa-heading")),villaSource(v,v.pin),
      v.viewing_question?box("row",btn("Открыть переписку",()=>openVilla(v)),rejectButton(v)):offerButtons(v))))):null;
}
function viewingLabel(p){
  if(p.state==="confirmed"||(p.state==="reserved"&&p.detail==="Ранее согласовано в переписке"))return "Просмотр согласован";
  return p.arrival_end&&p.state==="reserved"?"Ждём подтверждения продавца":states[p.state]||p.state;
}
function viewingTime(p){return day(p.start)+(p.arrival_end?"–"+p.arrival_end.slice(11,16):"")+" · Бали"}
function viewing(p){
  const villa=s.villas.find(v=>v.id===p.villa);
  const earlier=p.state==="reserved"&&p.detail==="Ранее согласовано в переписке";
  const channel=channelName[p.channel];
  const label=viewingLabel(p);
  const phone=p.phone||"", number=phone.replace(/\D/g,"");
  const contact=channel?[channel,p.agent,phone].filter(Boolean).join(" · "):[p.agent,phone].filter(Boolean).join(" · ");
  const chat=p.channel==="whatsapp"&&number?"https://wa.me/"+number:
    p.channel==="messenger"&&/^https:\/\/(?:www\.)?(?:facebook|messenger)\.com\/(?:messages\/)?(?:e2ee\/)?t\//.test(p.thread||"")?p.thread:"";
  const source=villaSource(villa||p,p.pin);
  if(source)source.classList.add("viewing-source");
  const details=villa?el("details",{class:"viewing-details"},el("summary",{},"Карточка виллы"),
    villa.note&&villa.note!==villa.title?el("p",{},villa.note):null,
    [villa.area,villa.beds,villa.price].filter(Boolean).length?el("p",{},[villa.area,villa.beds,villa.price].filter(Boolean).join(" · ")):null,
    villa.next_step?muted(villa.next_step):null,
    villa.sheetrow?muted("Строка "+villa.sheetrow+" в таблице"):null):null;
  const photos=photoPair(villa||p);
  const c=box("card",flag(label,earlier||p.state==="confirmed"?"green":"gold"),el("h3",{},viewingTime(p)),
    el("p",{},p.title),photos,source,details,el("p",{class:"visit-contact"},contact||"Контакт пока не указан"),
    !channel?muted("Канал переписки пока не указан"):null,p.detail&&!earlier?muted(p.detail):null,
    box("row",link(chat,"Открыть "+channel),link(p.pin,"Карта")));
  c.id="visit-"+p.id;
  if(new Date(p.start)<new Date(s.now))c.prepend(flag("Время прошло"));
  if(p.state==="offered"&&villa?.offer_review==="pending")c.append(offerButtons(villa));
  else if(p.state==="offered")c.append(box("row",...["approve","other"].map((a,i)=>btn(["Подтвердить время","Другое время"][i],()=>action("decision",{id:p.id,action:a}).catch(()=>{}),i===0?"primary":"")),rejectButton(villa||p,p)));
  else if(["reserved","recorded","calendar_pending","confirmed"].includes(p.state)){
    if(new Date(p.start).getTime()+20*60000<=new Date(s.now).getTime()){
      c.append(btn("Отклонить после просмотра",()=>action("reject",{kind:"viewing",subject:p.id,expected:p.state,comment:""}).catch(()=>{}),"reject-action"));
    }else c.append(rejectButton(villa||p,p));
  }
  const rejection=(s.rejections||[]).find(r=>r.subject===p.id||r.kind==="offer"&&r.villa===p.villa&&p.state==="revoked");
  if(rejection?.comment)c.append(el("p",{class:"reject-comment"},el("b",{},"Причина отказа")," · ",rejection.comment));
  return c;
}
function overview(){
  const open=s.proposals.filter(p=>["offered","recorded","calendar_pending","reserved","confirmed"].includes(p.state));
  const rows=[
    ["1 · Поиск","Все сохранённые карточки",s.villas.length+" вилл","Вся база"],
    ["2 · Отправка","Запросы доступности агентам",Object.values(s.inquiries||{}).filter(c=>!c.reply).length+" без ответа","Подбор"],
    ["3 · Переписка","Входящие и ручные исходящие",s.messages.length+" реплик","Вся переписка"],
    ["4 · Переговоры","Условия, даты и альтернативы",s.messages.filter(m=>!m.villa).length+" без привязки","Вся переписка"],
    ["5 · Согласование","Предложения точного времени",open.filter(p=>p.state==="offered").length+" на согласовании","Просмотры"],
    ["6 · Календарь","Окна, дорога и личные резервы",open.filter(p=>p.state!=="offered").length+" в расписании","Просмотры"]];
  return [offerNotice(),title("Координатор"),mode==="demo"?btn("Начать тест заново",()=>action("reset-demo").catch(()=>{})):null,box("flow",rows.map(r=>el("button",{class:"step",onclick:()=>{if(r[3]==="Подбор")reviewFilter="verify";if(r[3]==="Вся база"){catalogScope="all";catalogDecision="all";availability="all";query=""}go(r[3])}},el("b",{},r[0]),el("span",{},r[1]),el("em",{},r[2])))),
    title("Ближайшие просмотры"),open.length?box("grid",open.map(viewing)):empty("Предложений пока нет."),
    rejectedHistory(),
    box("line",el("h3",{},"Последние проверки")),box("grid",s.health.map(h=>box("card",el("b",{},h.k.replace("health:","").replace("sheet_read","Снимок таблицы")),muted(h.v)))),
    box("line",el("h3",{},"Последние действия")),s.activity.length?table(["Агент","Время Бали","Действие"],s.activity.slice(0,8).map(a=>[a.agent,day(a.stamp),a.detail])):empty("Журнал пуст.")];
}
function table(headers,rows){return box("scroll",el("table",{},el("thead",{},el("tr",{},headers.map(h=>el("th",{},h)))),el("tbody",{},rows.map(r=>el("tr",{},r.map(x=>el("td",{class:"wrap"},x)))))))}
function bindGallerySwipe(frame,move){
  let start=null,swiped=false;
  frame.addEventListener("touchstart",e=>{
    start=e.touches.length===1?e.touches[0]:null;swiped=false;
  },{passive:true});
  frame.addEventListener("touchend",e=>{
    const end=e.changedTouches[0];
    if(start&&end){const dx=end.clientX-start.clientX,dy=end.clientY-start.clientY;
      if(Math.abs(dx)>45&&Math.abs(dx)>Math.abs(dy)*1.5){move(dx<0?1:-1);swiped=true}
    }
    start=null;
  },{passive:true});
  frame.addEventListener("touchcancel",()=>{start=null});
  frame.addEventListener("click",e=>{if(swiped){swiped=false;e.preventDefault();e.stopPropagation()}},true);
}
function photoCarousel(v,index,dialog,expanded=false,onChange=null){
  const photos=v.photos;
  const image=el("img",{referrerpolicy:"no-referrer",draggable:false});
  const full=el("button",{type:"button",class:"gallery-enlarge","aria-label":"Увеличить фото"},image);
  const frame=box("gallery-frame",expanded?image:full);
  const failure=el("span",{class:"cover-missing",hidden:""},"Фото временно недоступно");frame.append(failure);
  image.onerror=()=>{image.hidden=true;failure.hidden=false};
  const count=el("span",{class:"gallery-count","aria-live":"polite","aria-atomic":"true"});
  const source=el("span",{});
  const size=expanded?"original":"view";
  let direction=1;
  function preload(){
    if(dialog.open)warmPhotos(photos,index,size,[direction]);
  }
  image.onload=preload;
  function show(next){
    index=(next+photos.length)%photos.length;
    const photo=photos[index];
    image.alt=(photo.kind==="video_frame"?"Кадр из видео":"Фото "+(index+1))+" · "+v.title;
    image.hidden=false;failure.hidden=true;image.fetchPriority="high";image.src=photoUrl(photo.url,size);
    count.textContent=photo.kind==="video_frame"?"Кадр из видео":(index+1)+" / "+photos.length;
    if(expanded)source.replaceChildren(...[link(photo.source||v.url,"Источник фото")].filter(Boolean));
    if(onChange)onChange(index);
    preload();
  }
  full.onclick=()=>openPhotoViewer(v,index,show);
  if(photos.length>1){
    for(const [direction,label,icon] of [[-1,"Предыдущее фото","❮"],[1,"Следующее фото","❯"]]){
      frame.append(el("button",{type:"button",class:"gallery-arrow "+(direction<0?"prev":"next"),"aria-label":label,
        title:label,onclick:()=>move(direction)},icon));
    }
    function move(step){direction=step;show(index+step)}
    dialog.addEventListener("keydown",e=>{
      if(e.altKey||e.ctrlKey||e.metaKey||e.shiftKey||e.target.closest("input,textarea,select,[contenteditable=true]"))return;
      if(e.key==="ArrowLeft"||e.key==="ArrowRight"){
        e.preventDefault();move(e.key==="ArrowLeft"?-1:1);
      }
    });
    bindGallerySwipe(frame,move);
  }
  show(index);
  return el("section",{class:"card-gallery","aria-label":"Фотографии виллы"},frame,box("gallery-caption",count,source));
}
function dismissDialogOnBackground(dialog,close){
  // Native dialogs report backdrop clicks on the dialog itself.
  function dismissible(event){
    return event.target===dialog||Boolean(event.target.closest(".dialog-close-strip")&&!event.target.closest("button"));
  }
  let pressedOnBackground=false;
  dialog.addEventListener("pointerdown",event=>{pressedOnBackground=dismissible(event)});
  dialog.addEventListener("click",event=>{
    if(pressedOnBackground&&dismissible(event))close();
    pressedOnBackground=false;
  });
}
function openPhotoViewer(v,index,onChange){
  const dlg=el("dialog",{class:"villa-photo","aria-label":"Увеличенные фотографии"});
  let selected=index;
  const close=()=>{onChange(selected);dlg.close()};
  dlg.append(photoCarousel(v,index,dlg,true,value=>{selected=value}),box("dialog-close-strip",btn("Закрыть",close)));
  dismissDialogOnBackground(dlg,close);
  document.body.append(dlg);dlg.oncancel=event=>{event.preventDefault();close()};dlg.onclose=()=>dlg.remove();dlg.showModal();
}
function listingMapFigure(v,compact=false){
  if(!v.facebook_map)return null;
  const picture=el("img",{src:v.facebook_map.url,alt:"Примерное расположение на карте Facebook · "+v.title,
    loading:compact?"lazy":"eager",decoding:"async"});
  return el("figure",{class:compact?"listing-map-preview compact":"listing-map-preview"},picture);
}
const coverIndices=new Map();
// Retain a bounded set of decoded neighbors across swipes and list refreshes.
const warmedPhotos=new Map();
const visibleCoverWarmers=new WeakMap();
const coverObserver=new IntersectionObserver(entries=>{
  for(const {target,isIntersecting} of entries){
    if(isIntersecting)visibleCoverWarmers.get(target)?.();
  }
},{threshold:0.2});
function photoUrl(url,size){
  const revision=url.match(/^\/photos\/work\/([a-f0-9]{24})\/(\d+)\?v=([a-f0-9]{24}|base)$/);
  if(size!=="original"&&revision&&location.protocol==="https:")return "/scout-preview/"+revision.slice(1).join("/")+"/"+size;
  return size!=="original"&&url.startsWith("/photos/")?url+(url.includes("?")?"&":"?")+"preview="+size:url;
}
function setCoverPhoto(img,url){
  if(url.startsWith("/photos/")){
    const phone=matchMedia("(max-width:650px)").matches;
    img.sizes=phone?"93vw":"(max-width:990px) 46vw, min(31vw, 425px)";
    const width=phone?640:800;
    img.srcset=photoUrl(url,480)+" 480w, "+photoUrl(url,width)+" "+width+"w";
    img.src=photoUrl(url,width);
  }else{
    img.removeAttribute("srcset");
    img.src=url;
  }
}
function warmPhotos(photos,index,size,offsets){
  if(photos.length<2||document.hidden||navigator.connection?.saveData)return;
  for(const offset of offsets){
    const neighbor=(index+offset+photos.length)%photos.length;
    if(neighbor===index)continue;
    const url=photos[neighbor].url,key=size+":"+url;
    if(warmedPhotos.has(key))continue;
    const img=new Image();
    img.referrerPolicy="no-referrer";img.fetchPriority="low";
    warmedPhotos.set(key,img);
    if(warmedPhotos.size>24)warmedPhotos.delete(warmedPhotos.keys().next().value);
    if(size==="cover")setCoverPhoto(img,url);else img.src=photoUrl(url,size);
    img.decode().catch(()=>{if(warmedPhotos.get(key)===img)warmedPhotos.delete(key)});
  }
}
function thinkingButton(card,afterChange,onError=notice){
  if(!card||!["new","verify","rejected","thinking","excluded","contacted"].includes(card.review))return null;
  if(card.review==="contacted"&&!card.deferred&&!s.inquiries?.[card.villa]?.reply)return null;
  const saved=card.review==="thinking"||Boolean(card.deferred&&card.review==="contacted");
  const button=btn(saved?(card.review==="contacted"?"Вернуть в переписку":"Убрать из «Подумать»"):"Подумать",async()=>{
    button.disabled=true;
    try{
      const result=await action("search-review",{villa:card.villa,choice:saved?"new":"thinking"});
      if(afterChange)afterChange();
      notice(result.review==="contacted"?"Вилла возвращена в «Переписку».":result.review==="excluded"?"Вилла снова во вкладке «Вне условий».":saved?"Вилла возвращена в подбор.":"Вилла в «Подумать».");
    }catch(err){onError(err.message)}finally{button.disabled=false}
  },"thinking-button");
  button.setAttribute("aria-pressed",String(saved));
  return button;
}
function favoriteButton(v){
  const button=btn("",async()=>{
    button.disabled=true;
    try{
      const selected=button.getAttribute("aria-pressed")!=="true";
      const result=await action("favorite",{villa:v.id,selected},false);
      v.favorite=result.favorite;
      const current=s.villas.find(item=>item.id===v.id);
      if(current)current.favorite=result.favorite;
      for(const other of document.querySelectorAll(".favorite-button")){
        if(other.dataset.villa===v.id)paint(other,result.favorite);
      }
      if(tab==="Избранное")render();
      notice(selected?"Добавлено в избранное":"Убрано из избранного");
    }catch(err){notice(err.message)}finally{button.disabled=false}
  },"favorite-button");
  function paint(target,selected){
    target.setAttribute("aria-pressed",String(Boolean(selected)));
    target.title=selected?"Убрать из избранного":"В избранное";
    target.setAttribute("aria-label",target.title);
  }
  button.dataset.villa=v.id;
  button.innerHTML='<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12 20.5 3.7 12.7a5.3 5.3 0 0 1 7.5-7.5l.8.8.8-.8a5.3 5.3 0 0 1 7.5 7.5Z"/></svg>';
  paint(button,v.favorite);
  return button;
}
function photoPair(v){
  const photos=v.photos||[];
  let index=Math.min(coverIndices.get(v.id)||0,Math.max(0,photos.length-1));
  const cover=box("listing-cover");
  const open=btn("",()=>openVilla(v,null,index,false),"cover-open");
  const img=el("img",{alt:v.title,loading:"lazy",referrerpolicy:"no-referrer"});
  const missing=el("span",{class:"cover-missing"},photos.length?"Фото временно недоступно":"Пока нет фото");
  const count=el("span",{class:"cover-count"});
  function show(at){
    index=(at+photos.length)%photos.length;coverIndices.set(v.id,index);
    img.hidden=false;missing.hidden=true;
    setCoverPhoto(img,photos[index].url);
    count.textContent=photos[index].kind==="video_frame"?"Кадр из видео":(index+1)+" / "+photos.length;
    open.setAttribute("aria-label","Открыть карточку · "+v.title+" · "+(photos[index].kind==="video_frame"?"кадр из видео":"фото "+(index+1)));
  }
  img.onerror=()=>{img.hidden=true;missing.hidden=false};

  open.append(img,missing);cover.append(open);
  if(photos.length){
    show(index);
    if(photos.length>1){
      let direction=1,visible=false;
      const warm=()=>{if(visible&&img.complete&&img.naturalWidth)warmPhotos(photos,index,"cover",[direction])};
      const prime=()=>{visible=true;warm()};
      img.onload=warm;
      visibleCoverWarmers.set(cover,prime);
      coverObserver.observe(cover);
      function move(dir){
        direction=dir;visible=true;
        img.loading="eager";
        img.fetchPriority="high";
        show(index+dir);
        warm();
      }
      bindGallerySwipe(open,move);
      for(const [dir,label,icon] of [[-1,"Предыдущее фото","‹"],[1,"Следующее фото","›"]]){
        const arrow=btn(icon,()=>move(dir),"cover-arrow "+(dir<0?"prev":"next"));
        arrow.setAttribute("aria-label",label);cover.append(arrow);
      }
    }
    if(photos.length>1||photos[index].kind==="video_frame")cover.append(count);
  }else{img.hidden=true;open.setAttribute("aria-label","Открыть карточку · "+v.title)}
  if(s.villas.some(item=>item.id===v.id))cover.append(favoriteButton(v));
  if(v.facebook_map)return box("listing-media",cover,listingMapFigure(v,true));
  return cover;
}
function favorites(){
  const list=s.villas.filter(v=>v.favorite);
  return [title("Избранное"),list.length?box("grid",...list.map(v=>{
    const card=s.search_cards.find(c=>c.villa===v.id);
    return villaTile(v,photoPair(v),el("h3",{},btn(v.title,()=>openVilla(v),"villa-heading")),
      muted([v.area,card?leaseRate(card):v.price].filter(Boolean).join(" · ")),
      card?flag(reviewLabels[reviewStage(card)]):null);
  })):empty("Здесь появятся виллы, которые ты отметишь сердечком.")];
}
function reviewStage(card,contact=s?.inquiries?.[card?.villa],villa=villasById.get(card?.villa)){
  if(!card)return null;
  if(!card.deferred&&!["rejected","excluded","thinking"].includes(card.review)&&agreedViewing(villa))return "agreed";
  if(card.review==="contacted")return card.deferred?"thinking":contact?.reply?"contacted":"verify";
  if(card.review==="yearly")return "thinking";
  return card.review==="verify"?"new":card.review;
}
function contactStatus(contact){
  if(contact?.delivery_state)return replyState[contact.delivery_state]||contact.delivery_state;
  if(contact?.reply)return contact.needs_reply?"Нужно ответить":contact.last_direction==="out"?"Вы ответили":"Агент ответил";
  if(contact?.state==="sent")return "Отправлено агенту · ждём ответа";
  if(contact?.state==="failed")return "Запрос агенту не отправлен";
  return replyState[contact?.state]||"Запрос подготовлен";
}
function needsMessengerHistory(contact){
  return contact?.state==="failed"&&contact.channel==="messenger"&&/восстанов|restore|\bpin\b/i.test(contact.error||"");
}
function contactFailureDetail(contact){
  if(contact?.state!=="failed")return "";
  return needsMessengerHistory(contact)?"Messenger просит восстановить историю чатов.":contact.error||"";
}
function contactPreview(c){
  const contact=s.inquiries?.[c.villa];
  const failure=contact?.state==="queued"?contact.error:contactFailureDetail(contact);
  if(contact?.reply&&contact.last_body){
    const when=new Date(contact.last_stamp);
    const time=el("time",{datetime:contact.last_stamp},new Intl.DateTimeFormat("ru-RU",{
      timeZone:"Asia/Makassar",hour:"2-digit",minute:"2-digit",
      ...(contact.last_stamp.slice(0,10)===s.now.slice(0,10)?{}:{day:"numeric",month:"short"})
    }).format(when));
    const dismiss=contact.needs_reply?btn("Нужно ответить",async e=>{
      e.stopPropagation();
      dismiss.disabled=true;
      try{await action("dismiss-reply",{villa:c.villa,message:contact.last_message,revision:contact.last_revision})}
      catch{dismiss.disabled=false}
    },"dismiss-reply"):null;
    if(dismiss)dismiss.title="Снять отметку с этого сообщения";
    return box("contact-preview chat-snippet",box("snippet-meta",
      el("b",{},contact.last_direction==="out"?"Вы":"Агент"),contact.delivery_state?el("strong",{},contactStatus(contact)):null,dismiss,time),
      el("p",{class:"snippet-body"},messageText(contact.last_body)));
  }
  return box("contact-preview",el("strong",{},contactStatus(contact)),
    contact?.reply?el("p",{class:"agent-reply"},contact.reply):failure?muted(failure):null);
}
function leaseBadge(card){
  return card?.lease_term?flag(card.lease_term==="yearly"?"Годовая аренда":"Долгий срок","lease-term"):null;
}
const formatIDR=amount=>new Intl.NumberFormat("ru").format(amount)+" IDR";
function leaseRate(card){
  if(card.lease_term){
    return (card.annual_idr?formatIDR(card.annual_idr)+" / год · ":"")+"Месячная ставка уточняется";
  }
  return card.monthly_idr==null?"Цена не указана":formatIDR(card.monthly_idr)+" / мес.";
}
function inquiryLabel(card){return card.lease_term?"Спросить о короткой аренде":"Узнать доступность"}
function canRequestAvailability(review){return ["new","yearly","thinking","verify","excluded"].includes(review)}
function excludedReason(card){return card?.review==="excluded"?muted(card.reason?.trim()||"Причина не указана."):null}
function restoreButton(v,afterRestore,onError=notice){
  const button=btn("Вернуть в подбор",async()=>{
    button.disabled=true;
    try{
      const result=await action("search-review",{villa:v.id,choice:"restore"});
      if(afterRestore)afterRestore();
      const stage=reviewStage({review:result.review});
      notice("Возвращено в «"+reviewLabels[stage]+"». ");
      $("#feedback").append(btn("Показать",()=>{
        reviewFilter=stage;
        go("Подбор");
      }));
    }catch(err){onError(err.message)}finally{button.disabled=false}
  },"primary");
  return button;
}
let reviewFilter=location.hash==="#yearly"?"thinking":"new";
let criteriaDraft=null;
function tasks(){
  const configured=()=>criteriaDraft||s.search_criteria;
  const save=el("button",{type:"submit",class:"primary",disabled:!criteriaDraft},"Сохранить условия");
  const hint=el("p",{class:"sub",role:"status"});
  let saving=false;
  function change(key,value){
    criteriaDraft={...configured(),[key]:value};
    save.disabled=saving;
    hint.textContent="";
  }
  function pills(key,label,names={}){
    return el("div",{class:"criteria-pills",role:"group","aria-label":label},s.search_options[key].map(value=>{
      const button=btn(names[value]||value,()=>{
        const current=configured()[key];
        const selected=current.includes(value);
        change(key,selected?current.filter(item=>item!==value):[...current,value]);
        button.setAttribute("aria-pressed",String(!selected));
      },"criteria-pill");
      button.setAttribute("aria-pressed",String(configured()[key].includes(value)));
      return button;
    }));
  }
  const dayMillis=86_400_000;
  const dayIndex=value=>Date.parse(value+"T00:00:00Z")/dayMillis;
  const isoDay=index=>new Date(index*dayMillis).toISOString().slice(0,10);
  const today=dayIndex(s.now.slice(0,10));
  function dateControl(key,label,past){
    const value=configured()[key];
    const index=dayIndex(value);
    const range=el("input",{type:"range",min:past?Math.min(today-60,index||today):today,max:past?today:Math.max(today+90,index||today),value:index||today,"aria-label":label+" — ползунок"});
    const date=el("input",{type:"date",value,required:"",[past?"max":"min"]:isoDay(today),"aria-label":label});
    range.setAttribute("aria-valuetext",shortPublished(value)||value);
    range.oninput=()=>{
      date.value=isoDay(Number(range.value));
      range.setAttribute("aria-valuetext",shortPublished(date.value));
      change(key,date.value);
    };
    date.oninput=()=>{
      const index=dayIndex(date.value);
      if(Number.isFinite(index)){
        if(past)range.min=Math.min(Number(range.min),index);
        else range.max=Math.max(Number(range.max),index);
        range.value=index;
        range.setAttribute("aria-valuetext",shortPublished(date.value));
      }
      change(key,date.value);
    };
    return box("criteria-range",el("label",{},label,date),range);
  }
  const millions=configured().monthly_idr/1_000_000;
  const amount=el("input",{type:"number",min:1,max:500,step:"any",value:millions,required:"","aria-label":"Потолок аренды, млн IDR в месяц"});
  const budget=el("input",{type:"range",min:1,max:Math.max(100,millions),step:.5,value:millions,"aria-label":"Потолок аренды — ползунок","aria-valuetext":millions+" млн IDR"});
  function setBudget(value){
    budget.setAttribute("aria-valuetext",value+" млн IDR");
    change("monthly_idr",Math.round(Number(value)*1_000_000));
  }
  budget.oninput=()=>{amount.value=budget.value;setBudget(budget.value)};
  amount.oninput=()=>{budget.max=Math.max(100,Number(amount.value));budget.value=amount.value;setBudget(amount.value)};
  const map=el("a",{href:"/area.html",target:"_blank",rel:"noopener",class:"assignment-map"},"Открыть карту зоны поиска ↗");
  const section=(heading,...content)=>el("section",{class:"assignment-section"},el("h3",{},heading),box("criteria-fields",...content));
  const editor=el("form",{class:"criteria-form"},
    section("Где искать",pills("areas","Районы"),map),
    section("Что искать",pills("housing","Тип жилья",{villa:"Вилла целиком",house:"Дом в комплексе",room:"Комната в общей вилле",apartment:"Отдельная квартира"}),
      el("h4",{},"Спальни"),pills("bedrooms","Число спален")),
    section("Даты и бюджет",box("criteria-dates",dateControl("published_from","Объявления с",true),dateControl("move_in_by","Заезд до",false)),
      box("criteria-range",el("label",{},"Потолок аренды, млн IDR в месяц",amount),budget),
      muted("Обязательные доплаты уточняем отдельно. Срок аренды — до двух полных месяцев.")),
    box("criteria-save",save,hint));
  editor.onsubmit=async event=>{
    event.preventDefault();if(!criteriaDraft||saving)return;
    const submitted=criteriaDraft;
    save.disabled=saving=true;
    try{
      s.search_criteria=await action("search-criteria",submitted,false);
      if(criteriaDraft===submitted){criteriaDraft=null;hint.textContent="Условия сохранены для следующего поиска."}
    }catch(error){hint.textContent=error.message}
    finally{saving=false;save.disabled=!criteriaDraft}
  };
  return [title("Задания"),box("assignment",editor,...sources())];
}

function shortlistCards(byId){
  return (s.search_cards||[]).filter(c=>byId.has(c.villa)&&!byId.get(c.villa).duplicate_of);
}
function shortlist(){
  const byId=villasById;
  const sortDate=c=>reviewFilter==="contacted"?(s.inquiries?.[c.villa]?.last_stamp||s.inquiries?.[c.villa]?.replied_at):reviewFilter==="verify"?s.inquiries?.[c.villa]?.stamp:c.published;
  const needsReply=c=>Boolean(s.inquiries?.[c.villa]?.needs_reply);
  const cards=shortlistCards(byId).sort((a,b)=>
    (reviewFilter==="agreed"?(byId.get(a.villa).agreed_start||"9999").localeCompare(byId.get(b.villa).agreed_start||"9999"):0)||
    (reviewFilter==="contacted"?Number(needsReply(b))-Number(needsReply(a)):0)||(sortDate(b)||"").localeCompare(sortDate(a)||""));
  const filters=["new","verify","contacted","agreed","rejected","excluded","thinking"];
  const nav=box("row shortlist-filters",...filters.map(key=>{
    const label=reviewLabels[key]+" · "+cards.filter(c=>reviewStage(c)===key).length;
    const button=btn(label,()=>{reviewFilter=key;render()},reviewFilter===key?"on":"");
    if(key==="contacted"||key==="agreed"){
      const count=cards.filter(c=>reviewStage(c)===key&&needsReply(c)).length;
      if(count){
        const hint="Нужно ответить · "+count;
        button.append(el("span",{class:"reply-count","aria-hidden":"true",title:hint},count));
        button.setAttribute("aria-label",label+". "+hint);
      }
    }
    return button;
  }));
  const list=box("grid");
  async function choose(villa,choice){
    try{await action("search-review",{villa,choice,run:s.run_id});if(choice==="contact")window.postMessage({type:"villa-panel-wake"},location.origin)}
    catch(err){notice(err.message)}
  }
  for(const c of cards.filter(item=>reviewStage(item)===reviewFilter)){
    const v=byId.get(c.villa);
    const rate=leaseRate(c);
    const pictures=photoPair(v);if(pictures)pictures.classList.add("property-gallery");
    const actions=box("row");
    if(c.review==="rejected")actions.append(restoreButton(v));
    if(canRequestAvailability(c.review)&&reviewFilter!=="agreed"){
      actions.append(btn("Отклонить",()=>choose(v.id,"rejected"),"reject-action"));
      const contact=btn(inquiryLabel(c),()=>choose(v.id,"contact"),"availability-action");contact.disabled=s.paused;actions.append(contact);
      const think=thinkingButton(c);
      if(think)actions.append(think);
    }
    if(c.review==="contacted"&&(s.inquiries?.[c.villa]?.reply||c.deferred)){
      actions.append(btn("Отклонить",()=>choose(v.id,"rejected"),"reject-action"),thinkingButton(c));
    }
    const visit=reviewFilter==="agreed"&&v.agreed_start?flag("Просмотр · "+day(v.agreed_start)+" Бали","green"):viewingBadge(v);
    const tile=villaTile(v,pictures,leaseBadge(c),visit,isRented(v)?flag(states.rented,"availability unavailable"):null,el("h3",{},btn(v.title,()=>openVilla(v),"villa-heading")),el("p",{},rate),
        muted([v.area,c.shared?"Комната в общей вилле":v.beds?v.beds+" сп.":"",shortPublished(c.published)].filter(Boolean).join(" · ")),
        excludedReason(c),c.review==="contacted"?contactPreview(c):null,actions.childElementCount?actions:null);
    if(needsReply(c))tile.classList.add("needs-reply");
    list.append(tile);
  }
  if(!list.childElementCount){
    const progress=s.search_progress;
    const noReader=reviewFilter==="new"&&progress?.phase==="offline"&&!progress.checked;
    list.append(empty(reviewFilter==="agreed"?"Пока нет согласованных просмотров.":noReader?"Здесь появятся подходящие виллы по мере проверки объявлений.":"В этом разделе пока нет объявлений."));
  }
  return [nav,list];
}
function villas(){
  const search=el("input",{type:"search",placeholder:"Район, телефон, описание или номер строки","aria-label":"Поиск вилл"});search.value=query;
  const list=box("grid"),filters=el("div",{class:"status-filters",role:"group","aria-label":"Доступность виллы"});
  const decisions=el("div",{class:"status-filters",role:"group","aria-label":"Отбор вилл"});
  const tally=el("p",{class:"sub","aria-live":"polite"});
  const cards=new Map(s.search_cards.map(card=>[card.villa,card]));
  const withDecisions=mode==="work"||cards.size>0;
  const hasRun=mode==="work"&&Boolean(s.search_progress?.run);
  const current=s.villas.filter(v=>v.current_search);
  const pool=hasRun&&catalogScope==="current"?current:s.villas;
  const scope=hasRun?box("batch-scope",
    btn("Этот прогон · "+current.length,()=>{catalogScope="current";render()},catalogScope==="current"?"on":""),
    btn("Вся база · "+s.villas.length,()=>{catalogScope="all";render()},catalogScope==="all"?"on":"")):null;
  const reviewOf=v=>v.available==="unsuitable"?"rejected":reviewStage(cards.get(v.id));
  const availabilityOf=v=>withDecisions&&v.available==="unsuitable"?"unknown":v.available||"unknown";
  const fill=()=>{
    const q=query.trim().toLowerCase();
    const found=pool.filter(v=>(availability==="all"||availabilityOf(v)===availability)&&
      (!withDecisions||catalogDecision==="all"||reviewOf(v)===catalogDecision)&&
      [v.title,v.area,v.note,v.personal_note,v.sheetrow,v.phone,v.source,v.agent,v.next_step].join(" ").toLowerCase().includes(q));
    tally.textContent="Показано "+found.length+" из "+pool.length;
    for(const button of filters.querySelectorAll("button"))button.setAttribute("aria-pressed",String(availability===button.value));
    for(const button of decisions.querySelectorAll("button"))button.setAttribute("aria-pressed",String(catalogDecision===button.value));
    const badges=v=>{
      const review=reviewOf(v),status=availabilityOf(v);
      return box("line",flag(v.source||"Подбор"),leaseBadge(cards.get(v.id)),flag(isRented(v)?states.rented:states[status],"availability "+status),viewingBadge(v),
        review&&review!=="yearly"?flag(reviewLabels[review],"catalog-"+review):null);
    };
    const details=v=>{
      const c=cards.get(v.id),rate=c?leaseRate(c):(v.price||"Цена не указана");
      return [v.area,c?.shared?"Комната":v.beds?v.beds+" сп.":"",rate].filter(Boolean).join(" · ");
    };
    list.replaceChildren(...found.map(v=>villaTile(v,
      photoPair(v),badges(v),el("h3",{},btn(v.title,()=>openVilla(v),"villa-heading")),el("p",{},details(v)),cards.get(v.id)?.published?muted("Опубликовано "+shortPublished(cards.get(v.id).published)):null,
      cards.get(v.id)?.review==="contacted"?contactPreview(cards.get(v.id)):null,
      v.personal_note?el("p",{class:"note-preview"},el("b",{},"Моя заметка")," · ",v.personal_note):null,
      box("row",btn("Открыть карточку",()=>openVilla(v)),cards.get(v.id)?.review==="rejected"?restoreButton(v):null,villaSource(v,v.pin),mapUrl(v.url)?link(v.url,"Карта"):null,v.next_step==="На отборе"&&!v.offer_review?btn("Хочу посмотреть",()=>action("interest",{id:v.id}).catch(()=>{})):null),
      v.offer_review==="pending"&&!v.closed?offerButtons(v):null)));
    if(!found.length)list.append(empty("По этому запросу и статусу вилл нет."));
  };
  filters.append(el("span",{class:"filter-label"},"Доступность"));
  const statuses=withDecisions?["all","available","unknown","unavailable"]:["all","available","unknown","unavailable","unsuitable"];
  for(const status of statuses){
    const b=btn(status==="all"?"Любая":states[status],()=>{availability=status;fill()},"filter "+status);
    b.value=status;filters.append(b);
  }
  decisions.append(el("span",{class:"filter-label"},"Отбор"));
  for(const [key,label] of [["all","Все решения"],["thinking","Подумать"],["rejected","Отклонены"],["excluded","Вне условий"]]){
    const b=btn(label,()=>{catalogDecision=key;fill()},"filter decision-filter");
    b.value=key;decisions.append(b);
  }
  search.oninput=()=>{query=search.value;fill()};fill();
  return [title("Вся база"),scope,search,filters,withDecisions?decisions:null,tally,list];
}
function conversations(){
  const im=form("Импорт переписки WhatsApp",[selector(),["thread","Номер контакта (можно взять из строки)"],["owner","Твоё имя в экспорте"],["text","Текст экспорта","textarea"],["offset","Часовой пояс экспорта","select","+08:00",[["+08:00","Бали · UTC+8"],["+03:00","Москва · UTC+3"],["+00:00","UTC"]]],["day_first","Дата в порядке день/месяц","checkbox",true]],d=>action("export-chat",d),"Прочитать");
  return [title("Вся переписка"),el("section",{id:"sync-result","aria-label":"Последняя проверка чатов"}),facebookImport(),screenshotImport(),el("details",{},el("summary",{},"Загрузить текст экспорта WhatsApp (.txt)"),im),
    ...s.messages.map(m=>box("card",box("line",el("b",{},m.title||"Нужно определить виллу"),flag(m.channel+" · "+(m.direction==="in"?"входящее":m.direction==="out"?"исходящее":"направление уточняется"))),muted(day(m.stamp)+" · "+m.thread),el("p",{class:"message-text"},messageText(m.body)),!m.villa?form("Привязка",[selector()],d=>action("attach",{message:m.id,villa:d.villa}),"Привязать"):null)),
    s.messages.length?null:empty("Сохранённые сообщения появятся здесь.")];
}
let agendaWeek=0;
function visitCalendar(){
  const millis=86400000;
  const now=new Date(s.now),day0=new Date(s.now.slice(0,10)+"T00:00:00Z");
  day0.setUTCDate(day0.getUTCDate()-((day0.getUTCDay()+6)%7)+agendaWeek*7);
  const keys=Array.from({length:7},(_,i)=>new Date(+day0+i*millis).toISOString().slice(0,10));
  const format=iso=>new Intl.DateTimeFormat("ru",{day:"numeric",month:"short",timeZone:"UTC"}).format(new Date(iso+"T12:00:00Z"));
  const header=box("calendar-toolbar",btn("‹",()=>{agendaWeek--;render()}),el("strong",{},format(keys[0])+" – "+format(keys[6])+" · Бали"),btn("›",()=>{agendaWeek++;render()}));
  header.firstChild.setAttribute("aria-label","Предыдущая неделя");header.lastChild.setAttribute("aria-label","Следующая неделя");
  const grid=box("week-grid");
  for(const [i,d] of keys.entries()){
    const col=box("calendar-day",el("strong",{},["Пн","Вт","Ср","Чт","Пт","Сб","Вс"][i]+" "+Number(d.slice(-2))));
    for(const p of s.proposals.filter(p=>p.start.slice(0,10)===d&&!["declined","cancelled","revoked","reschedule","conflict"].includes(p.state))){
      const past=new Date(p.start)<now,agreed=p.state==="confirmed"||p.detail==="Ранее согласовано в переписке";
      const event=btn(p.start.slice(11,16)+(p.arrival_end?"–"+p.arrival_end.slice(11,16):"")+" · "+p.title+(agreed?"":" · На согласовании"),()=>openVilla(villasById.get(p.villa),null,0,false,p),"calendar-event"+(agreed?"":" tentative")+(past?" past":""));
      event.setAttribute("aria-haspopup","dialog");
      event.title=past?"Время прошло":agreed?"Подтверждено":"Ожидает подтверждения";col.append(event);
    }
    grid.append(col);
  }
  return box("visit-calendar",header,grid);
}
function slots(){
  const date=new Date(s.now);
  const past=s.proposals.filter(p=>new Date(p.start)<date);
  const future=s.proposals.filter(p=>new Date(p.start)>=date);
  return [title("Просмотры"),visitCalendar(),box("grid",future.map(viewing)),past.length?el("details",{},el("summary",{},"Прошедшие · "+past.length),box("grid",past.slice().reverse().map(viewing))):null,rejectedHistory(),box("line",el("h3",{},"Доступность и дорога")),
    table(["Начало","Конец","Точка выезда"],s.windows.map(w=>[day(w.start),day(w.end),w.origin])),
    box("grid",form("Добавить окно по Бали",[["start","С","datetime-local"],["end","До","datetime-local"],["origin","Откуда выезжаешь"]],d=>action("window",{...d,start:d.start+"+08:00",end:d.end+"+08:00"})),
    form("Сколько ехать между двумя точками",[["origin","Откуда выезжаешь — название или ссылка на карту"],["dest","Куда едешь — название или ссылка на карту"],["minutes","Время в дороге, минут","number"]],d=>action("travel",d),"Сохранить время в пути"),
    form("Риелтор предложил время просмотра",[selector(),["channel","Где вы договорились","select","",[["","Выбери мессенджер"],["whatsapp","WhatsApp"],["messenger","Facebook Messenger"]]],["thread","Номер WhatsApp, имя в чате или ссылка на переписку"],["start","Когда предлагают приехать (время Бали)","datetime-local"],["pin","Где встречаетесь — адрес или ссылка на карту"]],d=>action("propose",{...d,start:d.start+"+08:00"}),"Добавить на согласование"))];
}
function sourceFresh(stamp,at=Date.now()){
  const age=at-Date.parse(stamp);
  return age>=0&&age<=3*60*60*1000;
}
function paintSourceTimes(){
  for(const badge of document.querySelectorAll("[data-source-checked]")){
    const fresh=sourceFresh(badge.dataset.sourceChecked);
    badge.classList.toggle("green",fresh);
    badge.classList.toggle("gold",!fresh);
  }
}
let intakeSelectedDay="",intakeMetric="count";
function intakeChart(){
  const rows=s.source_intake;
  if(!rows)return null;
  const today=s.now.slice(0,10);
  const shift=(day,offset)=>new Date(Date.parse(day+"T00:00:00Z")+offset*86400000).toISOString().slice(0,10);
  const palette=["#276754","#b53c60","#4e70a2","#b97929","#8063a2","#3d868e","#9a5949","#707e3b"];
  const counts=new Map(),totals=new Map(),names=new Map();
  const metrics=[["count","Добавлено"],["seen","В выдаче"],["checked","Проверено"],["matched","Подошло"]];
  const metricNames=new Map(metrics);
  const dayCounts=day=>{
    if(!counts.has(day))counts.set(day,new Map());
    return counts.get(day);
  };
  let unknown=0,first=today;
  for(const row of rows){
    if(!row.day){unknown+=row.count;continue}
    if(row.day<first)first=row.day;
    dayCounts(row.day).set(row.source,{count:row.count});
    totals.set(row.source,(totals.get(row.source)||0)+row.count);
    names.set(row.source,row.title);
  }
  for(const row of s.source_screening||[]){
    if(row.day<first)first=row.day;
    const bySource=dayCounts(row.day);
    const existing=bySource.get(row.source)||{count:0};
    bySource.set(row.source,{...existing,seen:row.seen,checked:row.checked,matched:row.matched});
    names.set(row.source,row.title);
  }
  const sources=[...names.keys()].sort((a,b)=>(totals.get(b)||0)-(totals.get(a)||0)||a.localeCompare(b));
  const colors=new Map(sources.map((key,i)=>[key,palette[i%palette.length]]));
  const section=el("section",{class:"card intake-chart","aria-labelledby":"intake-title"});
  const caption=el("h4",{id:"intake-title"},"Пополнение базы");
  const prev=btn("‹",()=>move(-7));
  const next=btn("›",()=>move(7));
  prev.setAttribute("aria-label","Предыдущие 7 дней");next.setAttribute("aria-label","Следующие 7 дней");
  const period=el("strong",{}),weekTotal=el("strong",{class:"intake-total"});
  const plot=el("div",{class:"intake-plot",role:"group","aria-label":"Добавлено карточек по дням"});
  const details=el("div",{class:"intake-breakdown","aria-live":"polite"});
  const week=el("div",{class:"intake-period"},prev,period,next);
  const metric=el("select",{"aria-label":"Показатель на графике"},metrics.map(([value,label])=>el("option",{value},label)));
  metric.value=intakeMetric;
  metric.onchange=()=>{intakeMetric=metric.value;paint()};
  section.append(box("intake-head",box("",caption,muted("По дням Бали")),week),
    box("intake-summary",metric,weekTotal," за 7 дней"),plot,details);
  if(unknown)section.append(muted("Карточки без даты добавления в журнале · "+unknown));
  let selected=intakeSelectedDay||today;
  let weekEnd=shift(today,-7*Math.floor(Math.max(0,Date.parse(today)-Date.parse(selected))/604800000));
  function summarize(values,metric){
    const measured=values.filter(value=>value!=null);
    const sum=measured.reduce((total,value)=>total+value,0);
    return {sum,label:metric==="count"?String(sum):!measured.length?"—":measured.length<values.length?"≥"+sum:String(sum)};
  }
  function choose(day){
    selected=day;intakeSelectedDay=day;
    for(const b of plot.children)b.setAttribute("aria-pressed",String(b.dataset.date===day));
    const found=counts.get(day)||new Map();
    const columns=metrics.slice(1).concat(metrics.slice(0,1));
    const values=[...found.values()];
    const body=[...found].sort((a,b)=>(b[1].seen??b[1].count)-(a[1].seen??a[1].count)||a[0].localeCompare(b[0])).map(([key,row])=>{
      const dot=el("i",{"aria-hidden":"true"});
      dot.style.backgroundColor=colors.get(key);
      return [box("intake-source",dot,names.get(key)),...columns.map(([m])=>row[m]??"—")];
    });
    body.unshift(["Сумма по источникам",...columns.map(([m])=>summarize(values.map(row=>row[m]),m).label)]);
    details.replaceChildren(el("h5",{},"По источникам · "+shortPublished(day)),
      found.size?table(["Источник",...columns.map(([,label])=>label)],body):muted("За этот день данных нет."));
    if(found.size)details.append(muted("В выдаче — видимые записи источника. Проверено — разбор завершён. Подошло — прошло фильтры, включая годовые варианты. Добавлено — впервые внесено в базу. Один объект может встретиться в разных источниках. «—» означает отсутствие данных, «≥» — неполный итог."));
  }
  function paint(){
    const days=Array.from({length:7},(_,i)=>shift(weekEnd,i-6));
    period.textContent=shortPublished(days[0])+" – "+shortPublished(weekEnd)+", "+weekEnd.slice(0,4);
    prev.disabled=days[0]<=first;next.disabled=weekEnd>=today;
    const dayValues=days.map(day=>[...(counts.get(day)?.values()||[])].map(row=>row[intakeMetric]));
    const values=dayValues.map(values=>summarize(values,intakeMetric)),peak=Math.max(1,...values.map(v=>v.sum));
    weekTotal.textContent=summarize(dayValues.flat(),intakeMetric).label;
    plot.setAttribute("aria-label",metricNames.get(intakeMetric)+" по дням");
    plot.replaceChildren(...days.map((day,i)=>{
      const bar=box("intake-bar");
      for(const key of sources){
        const n=counts.get(day)?.get(key)?.[intakeMetric];
        if(!n)continue;
        const segment=el("span",{title:names.get(key)+" · "+n});
        segment.style.flexGrow=n;segment.style.backgroundColor=colors.get(key);
        bar.append(segment);
      }
      bar.style.height=(100*values[i].sum/peak)+"%";
      const b=btn("",()=>choose(day),"intake-day");
      b.dataset.date=day;b.setAttribute("aria-label",shortPublished(day)+", "+metricNames.get(intakeMetric)+": "+values[i].label);
      b.append(el("strong",{},values[i].label),box("intake-track",bar),el("span",{},shortPublished(day)));
      return b;
    }));
    choose(selected);
  }
  function move(offset){
    weekEnd=shift(weekEnd,offset);
    selected=shift(selected,offset);
    paint();
  }
  paint();
  return section;
}
function sources(){
  const f=form("Добавить источник",[["url","Ссылка"]],async d=>{
    await action("sources",d);
    if(mode==="work")window.postMessage({type:"villa-panel-wake"},location.origin);
    notice(mode==="work"?"Источник добавлен в очередь проверки":"Источник сохранён в учебной базе");
  },"Добавить источник");
  f.elements.url.required=true;f.elements.url.placeholder="Ссылка на объявление, сайт или Telegram-канал";
  return [el("h3",{class:"assignment-sources-title"},"Источники"),intakeChart(),f,...s.sources.map(src=>{
    const fb=/^https:\/\/(?:www\.|m\.)?facebook\.com\//i.test(src.url);
    const matches=(s.source_links||[]).filter(r=>r.source_url===src.url).map(r=>s.villas.find(v=>v.id===r.villa)).filter(Boolean);
    const channel=/^https:\/\/t\.me\/([^/?#]+)\/?$/i.exec(src.url);
    const telegram=channel&&channel[1].toLowerCase()!=="hithouseapp";
    const waiting=telegram&&src.error==="Ожидает проверки в Telegram Web";
    const sourceTitle=telegram&&(!src.title||src.title==="t.me")?"@"+channel[1]:src.title||src.url;
    const queued=telegram&&src.requested&&mode==="work"?(s.search_progress?.paused||s.search_progress?.finished?"Проверим при следующем поиске":"В очереди текущего поиска"):"";
    const checked=Boolean(src.last);
    const partial=Boolean(src.group_issue&&src.group_issue===src.error&&src.attempt_scanned>0);
    const status=(partial?"Проверен частично · "+day(src.group_attempt)+" по Бали":"")||(!waiting&&src.error)||(checked?"Проверен · "+day(src.last)+" по Бали":src.error||queued||(mode==="demo"?"Учебный источник":fb?"Ожидает проверки в браузере":"В очереди на проверку"));
    const badge=flag(status,partial?"gold":src.error&&!waiting?"red":checked&&sourceFresh(src.last)?"green":"gold");
    if(checked&&(!src.error||waiting))badge.dataset.sourceChecked=src.last;
    return box("card source-card",link(src.url,sourceTitle),
      badge,partial?muted(src.error):null,checked&&waiting?muted("Текущая проверка в Telegram Web"):checked&&queued?muted(queued):null,src.group_observed!=null?muted("Разобрано публикаций · "+src.group_checked+" из "+src.group_observed+" · новых карточек · "+src.group_added):src.group_issue&&src.attempt_observed?muted("Предыдущая попытка · "+src.attempt_scanned+" из "+src.attempt_observed+" · новых карточек · "+src.attempt_added):src.scanned!=null?muted("Проверено публикаций · "+src.scanned+" · новых карточек · "+src.added):null,matches.length?el("details",{},el("summary",{},"Найденные виллы · "+matches.length),
        matches.map(v=>box("row",btn(v.title,()=>openVilla(v),"villa-heading")))):null);
  })];
}
function settings(){
  if(mode==="demo")return [title("Тестовый прогон"),muted("Данные, календарные резервы и решения сохраняются только в учебной базе.")];
  const c=s.config;
  return [title("Подключения"),box("grid",
    form("Google и журнал",[["sheet_id","ID рабочей Google Таблицы","text",c.sheet],["google_client","JSON Desktop OAuth Client","textarea"],["calendar_id","ID календаря для просмотров","text",c.calendar],["busy","Календари для проверки, через запятую","text",c.busy.join(",")],["sheet_sync","Синхронизировать рабочую таблицу","checkbox",c.sync],["journal_sheet_id","ID отдельной закрытой таблицы для полной переписки","text",c.journal],["routes_key","Ключ Google Routes (необязательно)","password"]],d=>action("settings",d)),
    box("card",el("h3",{},"Google OAuth"),muted(c.google?"Авторизация пройдена":c.client?"Клиент настроен":"Для авторизации нужен Desktop OAuth Client"),btn("Подключить Google",async()=>{try{location.href=(await action("oauth",{},false)).url}catch{}})),
    form("Личный Telegram",[["telegram_token","Токен бота от BotFather","password"],["telegram_chat","Числовой ID твоего личного чата","text",c.chat]],d=>action("settings",d)),
    form("WhatsApp для Mac",[["native_whatsapp","Читать рабочий чат через Accessibility","checkbox",c.native],["rotate","Переключать узнаваемые рабочие чаты в боковой панели","checkbox",c.rotate]],d=>action("settings",d)),
    box("card",el("h3",{},"Расширение Яндекса"),muted("Дополнительное подключение для фонового чтения. В чате Codex может открывать объявления напрямую в Яндекс Браузере."),el("p",{class:"mono"},s.paths.extension),btn("Показать ключ сопряжения",async e=>{try{const r=await action("pair",{},false);e.target.after(el("p",{class:"mono"},r.token));e.target.disabled=true}catch{}})),
    form("Разбор свободного текста",[["local_model","Имя установленной модели Ollama на этом Mac"]],d=>action("settings",d)))];
}
function updateRunStatus(p){
  const finished=!!p?.finished;
  const busy=startRequest||Boolean(p?.run&&!p.paused&&!finished&&mode==="work");
  $("#start-run").setAttribute("aria-busy",String(busy));
  $("#start-run").disabled=startRequest||(!p?.paused&&!finished);
  const pending=s.send_pending??s.drafts?.some(d=>["armed","queued","login_wait","inflight"].includes(d.state));
  $("#stop-run").disabled=!!p?.paused||(finished&&!pending);
  const stopLabel=finished&&pending?"Остановить отправку":"Остановить";
  $("#stop-run").setAttribute("aria-label",stopLabel);
  $("#stop-run").title=stopLabel;
}
function updateNavBadge(section,count,label){
  const button=$('#tabs button[aria-label="'+section+'"]');
  const badge=button.querySelector(".nav-count");
  badge.hidden=!count;
  badge.textContent=count||"";
  if(count)button.setAttribute("aria-description",label+" · "+count);
  else button.removeAttribute("aria-description");
}
function updateOfferBadge(count){
  updateNavBadge("Предложения",count,"Варианты для просмотра");
  document.title=(count?"("+count+") ":"")+"Bali Villa Scout";
}
function renderNavigation(){
  const nav=$("#tabs");
  if(!nav.childElementCount){
    for(const [name,,description,outline,accent] of sections){
      if(name==="Обзор"||(s.remote&&name==="Подключения"))continue;
      const icon=document.createElementNS("http://www.w3.org/2000/svg","svg");
      icon.setAttribute("viewBox","0 0 24 24");
      icon.setAttribute("aria-hidden","true");
      for(const d of [outline,accent]){
        const path=document.createElementNS(icon.namespaceURI,"path");
        path.setAttribute("d",d);icon.append(path);
      }
      const tip=el("span",{class:"nav-tip","aria-hidden":"true"},el("strong",{},name),description);
      const button=btn(icon,()=>go(name),"nav-item");
      button.setAttribute("aria-label",name);
      button.append(tip);
      if(name==="Предложения"||name==="Подбор")button.append(el("span",{class:"nav-count","aria-hidden":"true",hidden:""}));
      nav.append(button);
    }
  }
  for(const button of nav.children){
    const active=button.getAttribute("aria-label")===tab;
    button.classList.toggle("on",active);
    if(active)button.setAttribute("aria-current","page");else button.removeAttribute("aria-current");
  }
  updateOfferBadge(visibleOffers().length);
  const cards=shortlistCards(new Map(s.villas.map(v=>[v.id,v])));
  updateNavBadge("Подбор",cards.filter(c=>reviewStage(c)==="new").length,"Новые варианты");
}
function render(){
  coverObserver.disconnect();
  paintSchedule();
  drawSearchProgress(s.search_progress);
  updateRunStatus(s.search_progress);

  updateChatButton();
  renderNavigation();
  $("#view").replaceChildren(...sections.find(([name])=>name===tab)[1]().filter(Boolean));
  if(typeof renderSync==="function")renderSync(s.refresh);
}
load().catch(e=>notice(e.message));
setInterval(async()=>{
  if(document.hidden)return;
  if(tab==="Задания")paintSourceTimes();
  if(["Подбор","Обзор","Предложения","Вся база","Вся переписка","Просмотры"].includes(tab)&&!document.querySelector("#view details[open],dialog[open]")&&!document.activeElement.matches("input,select,textarea")){load({unchanged:true}).catch(e=>notice(e.message));return}
  if(mode==="work")try{
    const data=await req("/api/offers?mode=work");
    if(mode!=="work")return;
    updateOfferBadge(data.length);
  }catch{}
},20000);

