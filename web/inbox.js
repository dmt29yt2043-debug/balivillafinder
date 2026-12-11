"use strict";

const channelName={whatsapp:"WhatsApp",messenger:"Facebook Messenger",telegram:"Telegram"};
const replyState={composing:"Готовим ответ агенту",login_wait:"Ожидает входа в WhatsApp Web",queued:"В очереди · ожидает отправки",armed:"В очереди на отправку",inflight:"Проверяем отправку",sent:"Отправлено",uncertain:"Сверяем исходящее с перепиской",expired:"Отправка остановилась до открытия чата",superseded:"Снято с отправки",failed:"Не отправлено"};
function directChatUrl({channel,thread}){
  if(channel==="whatsapp"&&/^\d{7,15}$/.test(thread))return "whatsapp://send?phone="+thread;
  if(channel==="messenger"&&/^https:\/\/(?:www\.)?(?:facebook\.com\/messages|messenger\.com)\/(?:e2ee\/)?t\/[\w.-]+\/?$/.test(thread))return thread;
  if(channel==="telegram"&&/^https:\/\/t\.me\/[a-z][a-z0-9_]{4,31}$/.test(thread))return thread;
  if(channel==="telegram"&&/^https:\/\/web\.telegram\.org\/[ak]\/#\d+$/.test(thread))return thread;
  return "";
}
function villaChatLinks(villa,data){
  const used=[
    ...data.messages.filter(m=>m.villa===villa&&["in","out"].includes(m.direction)),
    ...data.replies.filter(r=>r.observed||r.state==="sent")
  ].filter(directChatUrl).sort((a,b)=>Date.parse(b.stamp)-Date.parse(a.stamp));
  const chats=new Map();
  for(const route of used.length?used:data.routes){
    const url=directChatUrl(route);
    if(url&&!chats.has(route.channel))chats.set(route.channel,{url,thread:route.thread});
  }
  return [...chats];
}
function duplicateNotice(v){
  const photos=v.photo_matches||{}, texts=new Set(v.description_matches||[]);
  const related=[...new Set([...Object.keys(photos),...texts])].map(id=>{
    const villa=s.villas.find(other=>other.id===id);
    return villa?{villa,count:photos[id]||0,card:s.search_cards.find(c=>c.villa===id)}:null;
  }).filter(Boolean).sort((a,b)=>Number(b.villa.opened)-Number(a.villa.opened)||b.count-a.count);
  const originals=new Set([...(v.original_aliases||[]),...(v.hithouse||[]).map(h=>h.original)]);
  originals.delete(v.url);
  originals.delete("");
  if(!related.length&&!originals.size)return null;
  const notice=el("details",{class:"duplicate-notice"},
    el("summary",{},related.length?"Возможный дубликат":"Есть повторная публикация"));
  for(const {villa,count,card} of related){
    const stage=reviewStage(card);
    const history=stage==="rejected"?"Уже отклонена":villa.favorite?"В избранном":
      card?.review==="thinking"||card?.deferred?"Отложена в «Подумать»":
      stage==="contacted"?"Уже в переписке":villa.opened?"Уже открывали":null;
    notice.append(el("p",{},btn(villa.title,()=>openVilla(villa),"villa-heading"),
      el("small",{},[count>1?"Совпали несколько фотографий":count?"Совпала одна фотография":null,
        texts.has(villa.id)?"Совпал текст объявления":null,history].filter(Boolean).join(" · "))));
  }
  for(const url of originals)notice.append(el("p",{},link(url,"Другая публикация этой виллы")));
  return notice;
}
function villaTile(v,...children){
  const card=box("article-card card",...children,duplicateNotice(v));
  card.onclick=e=>{if(!e.target.closest("a,button,input,select,textarea,label,summary"))openVilla(v)};
  return card;
}
async function openVilla(v,prepared=null,startPhoto=0,openChat=tab==="Подбор"&&["contacted","agreed"].includes(reviewFilter),event=null){
  const selectedMode=mode;
  const compact=Boolean(s.compact);
  const call=(cmd,data={})=>req("/api/action",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({mode:selectedMode,action:cmd,data:{villa:v.id,...data}})});
  const dlg=el("dialog",{class:"inbox-dialog","aria-label":"Карточка виллы"});
  const hint=el("p",{role:"status"}),history=box("message-list");
  const chatStatus=el("small",{class:"sub",role:"status"},"Загружаем переписку…");
  const chatHeading=box("conversation-heading");
  const scrollToChat=()=>chatHeading.scrollIntoView({block:"start"});
  const chatLinks=box("conversation-links");
  const chatNumber=el("span",{class:"conversation-number",hidden:""});
  const locationLine=el("p",{});
  const map=box("villa-location");
  const card=s.search_cards.find(c=>c.villa===v.id);
  const contacted=card?.review==="contacted";
  const inquiryText=el("p",{class:"villa-description"});
  const inquiry=el("details",{hidden:""},el("summary",{},"Новый текст запроса"),inquiryText);
  const contactLine=el("strong",{});
  const contactDetail=el("p",{class:"sub"});
  const restoreHistory=link("https://www.facebook.com/messages/","Открыть Messenger для восстановления");
  restoreHistory.hidden=true;
  const contactBanner=box("contact-status",contactLine,contactDetail,restoreHistory);
  contactBanner.hidden=true;
  contactBanner.setAttribute("aria-live","polite");
  let shownPin=null;
  function displayMap(messages){
    let latestPin;
    for(const message of [...messages].reverse()){
      if(message.villa!==v.id||message.direction!=="in"||!/(?:https?:\/\/|-?\d{1,2}\.\d{3,}\s*[,;])/i.test(message.body))continue;
      const parsed=SearchArea.parse(message.body);
      if(parsed.point||parsed.url){latestPin=parsed;break}
    }
    const savedPin=SearchArea.parse(v.pin||"");
    const result=latestPin||(savedPin.point||savedPin.url?savedPin:SearchArea.parse(v.url||""));
    const input=result.point?result.point.join(", "):result.short||"";
    const label=latestPin?"Точка из сообщения агента":"Сохранённый ориентир";
    const mapLink=result.url||(result.point?"https://www.google.com/maps/search/?api=1&query="+encodeURIComponent(result.point.join(",")):"");
    const key=input+"|"+label+"|"+mapLink;if(key===shownPin)return;shownPin=key;
    const address=[v.area,!savedPin.url&&!savedPin.point?v.pin:null].filter(Boolean).join(" · ");
    locationLine.replaceChildren(...(mapLink?[address?address+" · ":"",link(mapLink,"Открыть в картах")]:[address||"Адрес уточняется"]));
    const section=el("details",{class:"property-map"},el("summary",{},input?"На карте · показать точку":"Карта зоны поиска · "+(v.area||"район уточняется")));
    section.addEventListener("toggle",()=>{
      if(section.open&&!section.querySelector(".area-widget"))section.append(areaWidget(input,v.area,label));
    });
    map.replaceChildren(section);
  }
  let savedNote=v.personal_note||"",savingNote=false;
  const note=el("textarea",{rows:"3",placeholder:"Что понравилось? Что проверить на просмотре?"});
  note.value=savedNote;
  const noteHint=el("span",{role:"status","class":"sub"});
  const noteButton=el("button",{type:"submit",disabled:true},"Сохранить заметку");
  const noteForm=el("form",{class:"personal-note-form"},el("label",{},el("strong",{},"Моя заметка"),note),box("note-actions",noteButton,noteHint));
  note.oninput=()=>{noteButton.disabled=savingNote||note.value===savedNote;noteHint.textContent=""};
  noteForm.onsubmit=async e=>{
    e.preventDefault();
    if(savingNote||note.value===savedNote)return;
    savingNote=true;noteButton.disabled=true;note.readOnly=true;
    try{
      const result=await call("villa-note",{text:note.value,previous:savedNote});
      savedNote=result.personal_note;
      if(result.saved){
        note.value=savedNote;v.personal_note=savedNote;
        noteHint.textContent=savedNote?"Заметка сохранена":"Заметка удалена";
        await load();
      }else{
        noteHint.textContent="Заметка изменилась в другом окне. Сохранённый текст: "+(savedNote||"пусто")+". Нажми «Сохранить заметку», чтобы записать свой вариант.";
      }
    }catch(err){noteHint.textContent=err.message}
    finally{savingNote=false;note.readOnly=false;noteButton.disabled=note.value===savedNote}
  };
  function closeCard(){
    if(savingNote)return;
    if(note.value===savedNote||window.confirm("Закрыть карточку и удалить несохранённые изменения заметки?"))dlg.close();
  }
  dlg.oncancel=e=>{e.preventDefault();closeCard()};
  const unsuitableStep="Вручную · "+states.unsuitable;
  const statuses=["available","unknown","unavailable","rented","unsuitable"];
  const status=el("select",{"aria-label":card?"Доступность виллы":"Статус виллы"},statuses.map(k=>el("option",{value:k},k==="unsuitable"?"Не подходит":states[k])));
  const visitAction=el("option",{});status.append(visitAction);
  const visitBadge=flag("Просмотр согласован","green");
  const availabilityBadge=el("span",{},status);
  const statusHint=el("span",{class:"sub",role:"status"});
  function paintAvailability(){
    visitBadge.hidden=!agreedViewing(v);
    visitAction.hidden=Boolean(v.closed||(!v.manual_viewing&&agreedViewing(v)));
    visitAction.disabled=visitAction.hidden;
    visitAction.value=v.manual_viewing?"clear_viewing_agreement":"viewing_agreed";
    visitAction.textContent=v.manual_viewing?"Снять отметку о просмотре":"Просмотр согласован";
    status.value=isRented(v)?"rented":v.next_step===unsuitableStep?"unsuitable":v.available||"unknown";
    availabilityBadge.className="flag availability availability-control "+(status.value==="rented"?"unavailable":status.value);
  }
  paintAvailability();
  status.onchange=async()=>{
    const selected=status.value;
    status.disabled=true;
    try{
      Object.assign(v,await call("villa-status",{status:selected}));
      statusHint.textContent="Статус сохранён";
      await load();await reload();
    }
    catch(e){statusHint.textContent=e.message}finally{paintAvailability();status.disabled=false}
  };
  const routes=el("select",{"aria-label":"Куда отправить ответ"}),input=el("textarea",{"aria-label":"Текст ответа",placeholder:"Напиши ответ агенту",maxlength:"4000"});
  const send=el("button",{class:"primary",disabled:true},"Отправить"),compose=el("form",{},el("label",{},"Куда отправить",routes),input,send);
  const notes=el("textarea",{"aria-label":"Мои мысли",placeholder:"Например: поблагодари за фото и спроси, тихо ли в спальне по утрам.",maxlength:"4000",rows:"3"});
  const notesStatus=el("small",{class:"sub",role:"status"});
  const prepare=btn("Отправить",prepareReply,"primary");
  const notesPanel=box("reply-notes",notes,prepare,notesStatus);
  const directTab=btn("Написать ответ",()=>switchEditor(false));
  const notesTab=btn("Взять мысли и ответить",()=>switchEditor(true));
  const editors=box("reply-modes",directTab,notesTab);
  editors.setAttribute("role","group");editors.setAttribute("aria-label","Способ подготовки ответа");
  compose.insertBefore(editors,input);compose.insertBefore(notesPanel,input);
  let notesMode=false,preparing=false;
  const openWA=btn("Открыть черновик в WhatsApp",async()=>{
    if(!input.value.trim()){hint.textContent="Сначала введи текст ответа";return}
    try{await call("open-wa-draft",{thread:JSON.parse(routes.value).thread,body:input.value});hint.textContent="Черновик открыт в WhatsApp. Нажми отправку в чате."}catch(e){hint.textContent=e.message}
  });
  openWA.type="button";compose.append(openWA);
  const showFallback=()=>openWA.hidden=notesMode||s.remote||s.contact_transport==="browser"||selectedMode!=="work"||!routes.value||JSON.parse(routes.value).channel!=="whatsapp";
  showFallback();
  let pending=false,last="",knownRoutes="",knownChatLinks="";
  let detailData,fieldKey="",suggestionKey="";
  const draftKey=()=>routes.value?"villa-reply:"+JSON.stringify([selectedMode,v.id,routes.value]):"";
  const suggestionHint=el("div",{class:"reply-suggestion",role:"status"});
  compose.insertBefore(suggestionHint,input);
  function switchEditor(useNotes){
    notesMode=useNotes;
    directTab.setAttribute("aria-pressed",String(!useNotes));notesTab.setAttribute("aria-pressed",String(useNotes));
    notesPanel.hidden=!useNotes;input.hidden=useNotes;send.hidden=useNotes;suggestionHint.hidden=useNotes;showFallback();
    prepare.disabled=preparing||!routes.value||!notes.value.trim();
  }
  switchEditor(false);
  notes.oninput=()=>{
    notesStatus.textContent="";
    if(fieldKey)localStorage.setItem(fieldKey+":notes",notes.value);
    prepare.disabled=preparing||!routes.value||!notes.value.trim();
  };
  async function prepareReply(){
    if(preparing||!notesMode||!routes.value||!notes.value.trim())return;
    const key=draftKey(),source=notes.value.trim(),route=JSON.parse(routes.value);
    const saved=JSON.parse(localStorage.getItem(key+":submission")||"null");
    const id=saved?.notes===source?saved.nonce:crypto.randomUUID();
    localStorage.setItem(key+":submission",JSON.stringify({notes:source,nonce:id}));
    preparing=true;prepare.disabled=true;notes.readOnly=true;routes.disabled=true;
    notesStatus.textContent="Сохраняем задание…";
    try{
      const accepted=await call("send-notes",{...route,notes:source,nonce:id});
      if(accepted.state==="failed"||accepted.state==="superseded")throw Error("Предыдущая попытка завершилась. Подробности в переписке.");
      if(localStorage.getItem(key+":notes")?.trim()===source)localStorage.removeItem(key+":notes");
      localStorage.removeItem(key+":submission");
      if(key===draftKey()){notes.value="";notesStatus.textContent="Принято. Подготовим и отправим ответ в этот чат."}
      if(dlg.open)await reload();
    }catch(err){notesStatus.textContent=err.message}
    finally{preparing=false;notes.readOnly=false;routes.disabled=false;prepare.disabled=!routes.value||!notes.value.trim()}

  }
  async function updateSuggestion(){
    if(!detailData||pending)return;
    const key=draftKey(),route=routes.value?JSON.parse(routes.value):null;
    const changed=fieldKey!==key;
    if(changed){
      fieldKey=key;input.value=key?localStorage.getItem(key)||"":"";
      notes.value=key?localStorage.getItem(key+":notes")||"":"";notesStatus.textContent="";
      prepare.disabled=preparing||!key||!notes.value.trim();suggestionKey="";suggestionHint.textContent="";
    }
    if(!route||localStorage.getItem(key))return;
    const same=m=>m.channel===route.channel&&m.thread===route.thread;
    const latest=detailData.messages.filter(m=>same(m)&&m.villa===v.id&&["in","out"].includes(m.direction)).at(-1);
    const submitted=latest&&detailData.replies.some(r=>same(r)&&!r.observed&&Date.parse(r.stamp)>=Date.parse(latest.stamp)&&!["draft","superseded"].includes(r.state));
    if(!latest||latest.direction!=="in"||submitted){suggestionKey="";input.value="";suggestionHint.textContent="";return}
    const version=JSON.stringify([key,latest.id,latest.revision]);
    if(suggestionKey===version)return;
    suggestionKey=version;input.value="";suggestionHint.textContent="Готовим вариант ответа…";
    try{
      const answer=await call("suggest-reply",route);
      if(!dlg.open||pending||version!==suggestionKey||localStorage.getItem(key))return;
      suggestionHint.replaceChildren();
      if(answer.id===latest.id&&answer.revision===latest.revision&&answer.body){
        suggestionHint.append(el("strong",{},"Предложенный ответ"),el("p",{class:"message-text"},answer.body),btn("Вставить предложенный ответ",()=>{
          if(input.value.trim())return;
          input.value=answer.body;input.dispatchEvent(new Event("input"));input.focus();
        }));
      }
    }catch{
      if(version===suggestionKey){suggestionKey="";suggestionHint.textContent="Не удалось подготовить вариант ответа."}
    }
  }
  const retry=btn("Повторить отправку",async()=>{
    retry.disabled=true;
    try{await action("search-review",{villa:v.id,choice:"contact",retry:retry.value,run:s.run_id});await reload()}
    catch(e){hint.textContent=e.message}finally{retry.disabled=false}
  });
  retry.hidden=true;
  const stageBadge=card?flag(reviewLabels[reviewStage(card)],"catalog-"+reviewStage(card)):null;
  const restoreCard=card?restoreButton(v,closeCard,error=>{hint.textContent=error}):null;
  if(restoreCard)restoreCard.hidden=card.review!=="rejected";
  const choices=box("row villa-review-actions");
  const feedback=el("p",{class:"sub villa-review-feedback",role:"status"});
  const showReviewError=message=>{feedback.textContent=message};
  const choose=async(choice)=>{
    try{
      await action("search-review",{villa:v.id,choice,run:s.run_id});
      if(choice==="contact")window.postMessage({type:"villa-panel-wake"},location.origin);
      closeCard();
    }catch(e){showReviewError(e.message)}
  };
  let shownReview;
  function paintReviewActions(review){
    if(!card||shownReview===review)return;
    shownReview=review;
    choices.replaceChildren();
    feedback.textContent="";
    const canRequest=canRequestAvailability(review);
    if(canRequest){
      const ask=btn(inquiryLabel(card),()=>choose("contact"),"availability-action");
      ask.disabled=s.paused;
      choices.append(ask);
    }
    if(canRequest||review==="contacted")choices.append(btn("Отклонить",()=>choose("rejected"),"reject-action"));
    const think=thinkingButton({...card,review},closeCard,showReviewError);
    if(think)choices.append(think);
    choices.hidden=!choices.childElementCount;
  }
  let refreshing=null;
  const reload=()=>{
    if(!refreshing)refreshing=refreshDetail().finally(()=>{refreshing=null});
    return refreshing;
  };
  function showMessages(messages,replies,complete){
    const entries=messages.map(m=>({stamp:m.stamp,body:m.body,out:m.direction==="out",label:(m.direction==="out"?"Я":m.direction==="in"?"Агент":"Автор не определён")+" · "+channelName[m.channel]+(!m.villa?" · Общий чат, вилла уточняется":"")}));
    for(const r of replies.filter(r=>!r.observed)){
      const error=r.state==="expired"?"":contactFailureDetail(r)||r.error;
      const deadline=r.state==="queued"&&r.expires?" до "+day(r.expires)+" Бали":"";
      entries.push({stamp:r.stamp,body:r.body,out:true,failed:["failed","expired"].includes(r.state),
        cancel:r.cancel_reply?r.id:null,retry:r.retry_reply&&!s.paused?r.id:null,
        label:channelName[r.channel]+" · "+(replyState[r.state]||r.state)+deadline+(error?" · "+error:"")});
    }
    entries.sort((a,b)=>Date.parse(a.stamp)-Date.parse(b.stamp));
    if(!complete&&!entries.length)return;
    const fingerprint=JSON.stringify(entries);if(fingerprint===last)return;
    const follow=!last||history.scrollHeight-history.scrollTop-history.clientHeight<45;last=fingerprint;
    history.replaceChildren(...entries.map(m=>{
      const bubble=box("bubble "+(m.out?"out":"in")+(m.failed?" delivery-failed":""),el("small",{},m.label+" · "+day(m.stamp)+" Бали"),el("p",{class:"message-text"},messageText(m.body)));
      if(m.retry||m.cancel){
        const button=btn(m.retry?"Повторить отправку":"Снять с отправки",async()=>{
          button.disabled=true;
          try{await call("manual-reply",m.retry?{retry:m.retry}:{cancel:m.cancel});await reload()}
          catch(err){hint.textContent=err.message}finally{button.disabled=false}
        });
        bubble.append(button);
      }
      return bubble;
    }));
    if(!entries.length)history.append(empty("Пока нет сохранённых сообщений по этой вилле."));
    if(follow)history.scrollTop=history.scrollHeight;
  }
  async function refreshDetail(){
    const data=await call("villa-detail",{opened:!v.opened,listing:compact&&!detailData});if(!dlg.open)return;
    v.opened=true;
    showMessages(data.messages,data.replies,true);
    const check=data.web_checked&&(!data.archive_checked||data.web_checked>=data.archive_checked)
      ? ["WhatsApp Web",data.web_checked] : data.archive_checked ? ["WhatsApp на Mac",data.archive_checked] : null;
    const hasWhatsApp=data.routes.some(r=>r.channel==="whatsapp");
    chatStatus.textContent=check?check[0]+" · последняя проверка "+day(check[1])+" Бали":
      hasWhatsApp&&s.refresh?.whatsapp?.state==="pending"?"Ожидаем проверку диалога в WhatsApp Web.":
      hasWhatsApp?"Здесь сохранённая история. Для сверки с WhatsApp Web нажмите «Обновить чаты».":"";
    detailData=data;
    if(data.listing){
      for(const [index,source] of data.listing.photo_sources.entries()){
        if(v.photos[index])v.photos[index].source=source;
      }
      showListing(data.listing);
    }
    if(data.available&&!status.disabled&&document.activeElement!==status){
      v.available=data.available;
      v.next_step=data.next_step??v.next_step;
      v.visit=data.visit;v.agreed_start=data.agreed_start;v.manual_viewing=data.manual_viewing;v.closed=data.closed??v.closed;
      paintAvailability();
    }
    displayMap(data.messages);
    inquiry.hidden=!data.inquiry_preview;inquiryText.textContent=data.inquiry_preview||"";
    const currentReview=data.review??card?.review;
    if(stageBadge){
      const stage=reviewStage({...card,review:currentReview},data.contact,v);
      stageBadge.textContent=reviewLabels[stage];
      stageBadge.className="flag catalog-"+stage;
      restoreCard.hidden=currentReview!=="rejected";
      paintReviewActions(currentReview);
    }
    if(contacted){
      contactBanner.hidden=currentReview!=="contacted"||!["failed","expired","uncertain","login_wait"].includes(data.contact?.state);
      contactLine.textContent=contactStatus(data.contact);
      const restore=needsMessengerHistory(data.contact);
      contactDetail.textContent=contactFailureDetail(data.contact)+(restore&&data.retry_inquiry?" После восстановления нажми «Повторить отправку».":"");
      contactDetail.hidden=!contactDetail.textContent;
      restoreHistory.hidden=!restore;
      retry.hidden=currentReview!=="contacted"||!data.retry_inquiry||s.paused;
      retry.value=data.retry_inquiry||"";
    }
    if(!savingNote&&note.value===savedNote&&typeof data.personal_note==="string"){
      savedNote=data.personal_note;note.value=savedNote;
    }
    const chats=villaChatLinks(v.id,data);
    const chatKey=JSON.stringify(chats);
    if(knownChatLinks!==chatKey){
      const whatsapp=chats.find(([channel])=>channel==="whatsapp")?.[1];
      chatNumber.textContent=whatsapp?"+"+whatsapp.thread:"";
      chatNumber.hidden=!whatsapp;
      chatLinks.replaceChildren(...chats.map(([channel,{url}])=>{
        const anchor=channel==="whatsapp"
          ? el("a",{href:url,"aria-label":"Открыть в WhatsApp",title:"Открыть в WhatsApp"},"Открыть",
              el("img",{src:"/whatsapp.svg",alt:"",width:20,height:20}))
          : link(url,"Открыть в "+channelName[channel]);
        anchor.className="conversation-link";
        return anchor;
      }));
      knownChatLinks=chatKey;
    }
    const routeKey=JSON.stringify(data.routes);
    if(knownRoutes!==routeKey){
      const previous=routes.value;
      routes.replaceChildren(...data.routes.map(r=>el("option",{value:JSON.stringify(r)},channelName[r.channel]+" · "+r.thread)));
      if([...routes.options].some(o=>o.value===previous))routes.value=previous;
      if(!previous){
        const recent=[...data.messages].reverse().find(m=>m.villa===v.id&&data.routes.some(r=>r.channel===m.channel&&r.thread===m.thread));
        const option=recent&&[...routes.options].find(o=>{const r=JSON.parse(o.value);return r.channel===recent.channel&&r.thread===recent.thread});
        if(option)routes.value=option.value;
      }
      showFallback();knownRoutes=routeKey;send.disabled=!data.routes.length;
      if(!data.routes.length)hint.textContent="Личный контакт автора пока неизвестен.";
    }
    updateSuggestion();
  }
  input.oninput=()=>{
    if(fieldKey)localStorage.setItem(fieldKey,input.value);
    suggestionKey="";suggestionHint.replaceChildren();
    if(!input.value)updateSuggestion();
  };
  routes.onchange=()=>{send.disabled=pending||!routes.value;showFallback();updateSuggestion()};
  compose.onsubmit=async e=>{
    e.preventDefault();if(notesMode){await prepareReply();return}if(pending||!routes.value||!input.value.trim())return;
    const key=draftKey(),body=input.value,previous=JSON.parse(localStorage.getItem(key+":send")||"null");
    const nonce=previous?.body===body?previous.nonce:crypto.randomUUID();
    localStorage.setItem(key+":send",JSON.stringify({body,nonce}));
    pending=true;send.disabled=true;input.readOnly=true;routes.disabled=true;
    try{
      const accepted=await call("manual-reply",{...JSON.parse(routes.value),body,nonce});
      if(["expired","failed","uncertain","superseded"].includes(accepted.state)){
        hint.textContent=replyState[accepted.state];await reload();return;
      }
      localStorage.removeItem(key+":send");localStorage.removeItem(key);
      input.value="";suggestionHint.textContent="";
      hint.textContent=selectedMode==="demo"?"Ответ добавлен в учебный диалог":accepted.state==="sent"?"Ответ отправлен.":"Ответ в очереди. Результат появится в переписке.";
      window.postMessage({type:"villa-panel-wake"},location.origin);await reload();await load();
    }
    catch(err){hint.textContent=err.message}finally{pending=false;send.disabled=!routes.value;input.readOnly=false;routes.disabled=false}
  };
  dismissDialogOnBackground(dlg,closeCard);
  const headlineRate=card?.lease_term
    ? (card.annual_idr?formatIDR(card.annual_idr)+" / год":leaseBadge(card).textContent+" · цена не указана")
    : card?leaseRate(card):(v.price||"Цена не указана");
  const heading=box("villa-heading-info",el("h2",{},v.title),
    el("p",{class:"villa-heading-meta"},v.area||"Район не указан"," · ",el("strong",{},headlineRate)));
  dlg.append(box("dialog-close-strip card-dialog-header",heading,btn("Закрыть",closeCard)));
  if(event)dlg.append(el("section",{class:"card","aria-label":"Выбранный просмотр"},
    el("h3",{},viewingTime(event)),el("p",{},viewingLabel(event)),
    event.agent?muted(event.agent):null,event.detail?muted(event.detail):null,link(event.pin,"Точка встречи")));
  const contact=s.inquiries?.[v.id];
  const savedMessages=s.messages?.filter(m=>m.villa===v.id)||
    (contact?.reply?[{villa:v.id,direction:"in",channel:contact.reply_channel||contact.channel,stamp:contact.replied_at,body:contact.reply}]:[]);
  dlg.append(box("row",stageBadge,availabilityBadge,visitBadge,statusHint,restoreCard,
    contacted||savedMessages.length?btn("К переписке ↓",scrollToChat,"conversation-link"):null));
  const duplicates=duplicateNotice(v);
  if(duplicates)dlg.append(duplicates);
  if(v.photos?.length)dlg.append(photoCarousel(v,startPhoto,dlg));
  else dlg.append(el("p",{class:"no-listing-photos"},"В объявлении пока нет сохранённых фотографий."));
  if(card){
    const reason=excludedReason(card);
    if(reason)dlg.append(reason);
    paintReviewActions(card.review);
    dlg.append(choices,feedback);
  }
  if(v.facebook_map)dlg.append(listingMapFigure(v));
  dlg.append(el("h3",{},"Локация"),locationLine,map);
  displayMap([]);
  const description=box("villa-listing-description"),references=box("villa-listing-references");
  function showListing(listing){
    if(listing.author_description)description.append(el("h3",{},"Описание автора"),el("p",{class:"villa-description"},listing.author_description));
    if(listing.note)description.append(el("h3",{},v.source==="HitHouse App"?"Описание из HitHouse":"Сведения из объявления"),el("p",{class:"villa-description"},listing.note));
    for(const entry of listing.hithouse||[])references.append(box("row",link(entry.listing,"Карточка в HitHouse")));
    for(const r of listing.rejections||[])references.append(box("card",flag(r.kind==="offer"?"Предложение отклонено":"Просмотр отклонён","red"),r.comment?el("p",{class:"reject-comment"},r.comment):null));
    for(const src of listing.sources||[])references.append(box("card",link(src.url,"Источник"),src.description?el("p",{},src.description):null));
  }
  dlg.append(description);
  if(card){
    const money=leaseRate(card);
    if(card.lease_term)dlg.append(leaseBadge(card));
    dlg.append(el("h3",{},"Стоимость"),el("p",{},money));
    if(!card.lease_term&&card.monthly_idr!=null&&v.monthly_extras_idr!=null){
      dlg.append(muted("Обязательные доплаты · "+formatIDR(v.monthly_extras_idr)+" / мес."),
        el("strong",{},"Итого · "+formatIDR(card.monthly_idr+v.monthly_extras_idr)+" / мес."));
    }else dlg.append(muted("Итог с обязательными доплатами уточняется у автора."));
    if(card.lease_term&&card.listed_monthly_idr)dlg.append(muted("Ставка в карточке источника — "+new Intl.NumberFormat("ru").format(card.listed_monthly_idr)+" IDR / мес. Короткий срок требует согласования с автором."));
  }
  const original=villaSource(v,v.pin);
  if(original)dlg.append(original);
  dlg.append(references);
  if(!compact)showListing({...v,rejections:(s.rejections||[]).filter(r=>r.villa===v.id),
    sources:(s.source_links||[]).filter(r=>r.villa===v.id).map(rel=>s.sources.find(x=>x.url===rel.source_url)).filter(Boolean)});
  chatHeading.append(box("conversation-title",el("h3",{},"Переписка"),chatNumber),chatLinks);
  dlg.append(noteForm,chatHeading,chatStatus,history);
  if(contacted)dlg.append(contactBanner,inquiry,retry);
  dlg.append(compose,hint);
  document.body.append(dlg);dlg.showModal();
  showMessages(savedMessages,[],false);
  if(openChat||prepared)scrollToChat();
  const chatError=()=>{chatStatus.textContent="Не удалось обновить переписку. Повторяем загрузку…"};
  const timer=setInterval(()=>{if(!document.hidden&&!refreshing)reload().catch(chatError)},3500);
  dlg.onclose=()=>{
    clearInterval(timer);dlg.remove();
    if(tab==="Предложения")load().catch(e=>notice(e.message));
  };
  try{
    await reload();
    if(prepared&&dlg.open){
      const route=[...routes.options].find(o=>{const r=JSON.parse(o.value);return r.channel===prepared.channel&&r.thread===prepared.thread});
      input.value=prepared.body;
      if(route){routes.value=route.value;fieldKey=draftKey();localStorage.setItem(fieldKey,input.value);suggestionKey="";showFallback()}
      else{routes.selectedIndex=-1;send.disabled=true}
      hint.textContent=s.paused?"Черновик готов. Отправка на паузе.":"Проверь текст перед отправкой.";
      input.focus();
    }
  }catch(e){chatError();hint.textContent=e.message}
}
const refreshLogTime=new Intl.DateTimeFormat("ru-RU",{timeZone:"Asia/Makassar",day:"numeric",month:"short",hour:"2-digit",minute:"2-digit"});
const refreshLogVersions=new WeakMap();
const refreshLogStates={pending:"Проверяем…",stopped:"Проверка остановлена",offline:"Не проверялся в этом обновлении",error:"Не удалось проверить"};
function syncTotals(result,compact){
  if(result.checked==null)return "";
  if(compact&&result.state==="done"&&result.total===0)return "Нет привязанных диалогов.";
  return "проверено "+result.checked+" из "+result.total+", новых "+(compact?"сообщений":"реплик")+" "+(result.added??0)+".";
}
function renderSync(r){
  const time=$("#chat-log-time");
  const started=r?.started?new Date(r.started):null;
  time.hidden=!started||Number.isNaN(started.getTime());
  if(!time.hidden){
    time.dateTime=r.started;
    time.textContent=(r.manual===true?"По кнопке · ":r.manual===false?"В фоне · ":"")+refreshLogTime.format(started)+" · Бали";
  }
  const signature=JSON.stringify(r||{});
  for(const root of [$("#chat-report"),$("#sync-result")]){
    if(!root||refreshLogVersions.get(root)===signature)continue;
    refreshLogVersions.set(root,signature);
    if(!r?.id){
      root.replaceChildren(...(root.id==="chat-report"?[muted("Чаты ещё не проверялись.")]:[]));
      continue;
    }
    const open=root.querySelector("details")?.open||false;
    root.replaceChildren(...syncReport(r,open,root.id==="chat-report"));
  }
}
function syncReport(r,open,compact){
  const lines=[];
  for(const [key,label] of Object.entries(channelName)){
    const x=r[key];if(!x)continue;
    let detail=x.detail||"";
    const oldMissing=key==="whatsapp"&&detail.startsWith("Нет локальной переписки: ");
    const missing=x.missing||(oldMissing?detail.slice("Нет локальной переписки: ".length).split(", "):[]);
    if(oldMissing)detail="";
    if(x.state==="skipped")detail="Только WhatsApp в фоновой проверке.";
    const totals=syncTotals(x,compact);
    const channels=x.channels?.map(ch=>channelName[ch]).join(" и ")||label;
    const summary=[totals,detail].filter(Boolean).join(" ")||refreshLogStates[x.state]||"";
    lines.push(el("p",{},compact?el("strong",{},channels):channels,summary?" · "+summary:""));
    if(compact&&x.previous){
      const priorTime=new Date(x.previous.started);
      const label=Number.isNaN(priorTime.getTime())?"":" · "+refreshLogTime.format(priorTime);
      lines.push(muted("Последняя проверка "+channels+label+" · "+syncTotals(x.previous,true)));
    }
    if(missing.length)lines.push(el("details",open?{open:""}:{},
      el("summary",{},"Номера без истории на этом Mac · "+missing.length),
      muted("Локальная история недоступна. По кнопке «Обновить чаты» проверяются привязанные переписки в браузере."),
      el("ul",{},missing.map(phone=>el("li",{},phone)))));
  }
  return lines;
}
$("#refresh").onclick=async()=>{
  if(refreshRequest||refreshPending(s?.refresh))return;
  refreshRequest=true;updateChatButton();
  try{
    const current=await action("refresh-chats",{},false);
    appliedStatus=++statusSequence;
    s.refresh=current;renderSync(current);
    window.postMessage({type:"villa-panel-wake"},location.origin);
    if(!refreshPending(current)&&!document.querySelector("dialog[open],#view form:focus-within"))await load();
  }catch(e){notice(e.message)}
  finally{refreshRequest=false;updateChatButton();pollSearchProgress()}
};

function facebookImport(){
  const field=el("textarea",{"aria-label":"История Marketplace в JSON",placeholder:"Вставь экспорт локального расширения"});
  const result=el("p",{role:"status"});
  return el("details",{},el("summary",{},"Импорт сохранённой истории Facebook"),field,btn("Импортировать историю Facebook",async()=>{
    try{const obj=JSON.parse(field.value);const res=await action("market-history",obj,false);result.textContent="Диалогов "+res.checked.length+", новых сообщений "+res.added+".";field.value=""}catch(e){result.textContent=e.message}
  }),result);
}
