"use strict";
function screenshotImport(){
  const panel=box("screen-import"), status=el("p",{class:"sub",role:"status"}),review=box("review");
  const file=el("input",{type:"file",accept:"image/png,image/jpeg,image/webp","aria-label":"Выбрать скриншот WhatsApp",class:"visually-hidden"});
  const pick=btn("Выбрать файл",()=>file.click());
  const paste=btn("Вставить из буфера",async()=>{
    try{
      const items=await navigator.clipboard.read();
      for(const item of items){
        const mime=item.types.find(t=>["image/png","image/jpeg","image/webp"].includes(t));
        if(mime){await recognizeFile(await item.getType(mime));return}
      }
      status.textContent="Скопируйте изображение скриншота и нажмите ⌘V.";
    }catch{status.textContent="Щёлкните в область скриншота и нажмите ⌘V или выберите файл.";zone.focus()}
  },"primary");
  const zone=el("div",{class:"drop-zone",tabindex:"0","aria-label":"Вставить или перетащить скриншот WhatsApp"},
    el("h3",{},"Добавить переписку из скриншота"),
    el("p",{},"Скопируй скриншот и нажми ⌘V или перетащи его сюда. Перед сохранением можно поправить текст и выбрать виллу."),
    box("row",paste,pick,file));
  let generation=0;
  async function recognizeFile(image){
    const token=++generation;status.textContent="Распознаю текст на этом Mac…";review.replaceChildren();
    try{
      const r=await req("/api/screenshot-preview",{method:"POST",headers:{"Content-Type":image.type},body:image});
      if(!panel.isConnected||token!==generation)return;
      const filenameDate=(image.name||"").match(/\b(20\d{2}-\d\d-\d\d)\b/);
      showReview(r,filenameDate?.[1]||"",review,status);
      status.textContent="Проверь сообщения, дату и контакт.";
    }catch(e){if(token===generation)status.textContent=e.message}
  }
  panel.importFile=recognizeFile;
  file.onchange=()=>{if(file.files[0])recognizeFile(file.files[0]);file.value=""};
  zone.ondragover=e=>{e.preventDefault();zone.classList.add("dragging")};
  zone.ondragleave=()=>zone.classList.remove("dragging");
  zone.ondrop=e=>{e.preventDefault();zone.classList.remove("dragging");if(e.dataTransfer.files[0])recognizeFile(e.dataTransfer.files[0])};
  panel.append(zone,status,review);return panel;
}
document.addEventListener("paste",event=>{
  const panel=document.querySelector(".screen-import");
  const file=[...(event.clipboardData?.items||[])].find(item=>item.kind==="file"&&item.type.startsWith("image/"))?.getAsFile();
  if(panel&&file){event.preventDefault();panel.importFile(file)}
});
function showReview(result,captured,review,status){
  const digits=s=>String(s||"").replace(/\D/g,"");
  const option=(v,t)=>el("option",{value:v},t);
  const label=(t,n)=>el("label",{},t,n);
  const local=new Date();
  const dateString=d=>d.getFullYear()+"-"+String(d.getMonth()+1).padStart(2,"0")+"-"+String(d.getDate()).padStart(2,"0");
  const base=captured||dateString(local);
  const phone=el("input",{value:result.phone||"",placeholder:"Имя или номер из заголовка WhatsApp",required:""});
  const villa=el("select",{required:"","aria-label":"Вилла на скриншоте"});
  const candidates=s.villas.filter(v=>digits(result.phone)&&digits(v.phone)===digits(result.phone));
  const body=result.messages.map(m=>m.body).join(" ");
  const referenced=(candidates.length?candidates:s.villas).filter(v=>v.url&&body.includes(v.url.split("?")[0])||v.ref&&body.toLowerCase().includes(v.ref.toLowerCase()));
  const sorted=[...candidates,...s.villas.filter(v=>!candidates.includes(v))];
  villa.append(option("",candidates.length>1?"У этого контакта несколько вилл — выбери нужную":"Выбери виллу"),
    ...sorted.map(v=>option(v.id,(v.sheetrow?"№"+v.sheetrow+" · ":"")+v.title)));
  villa.value=referenced.length===1?referenced[0].id:candidates.length===1?candidates[0].id:"";
  const fillPhone=()=>{if(!phone.value)phone.value=s.villas.find(v=>v.id===villa.value)?.phone||""};
  villa.onchange=fillPhone;fillPhone();
  const offset=el("select",{},[["+08:00","Бали (UTC+8)"],["+03:00","Москва (UTC+3)"],["+00:00","UTC"]].map(x=>option(...x)));
  const minutes=-local.getTimezoneOffset();
  const defaultOffset=(minutes<0?"-":"+")+String(Math.floor(Math.abs(minutes)/60)).padStart(2,"0")+":"+String(Math.abs(minutes)%60).padStart(2,"0");
  if(![...offset.options].some(o=>o.value===defaultOffset))offset.append(option(defaultOffset,"На этом устройстве (UTC"+defaultOffset+")"));
  offset.value=defaultOffset;
  const defaultDay=el("input",{type:"date",value:base,required:""});
  const f=el("form",{},el("h3",{},"Проверка перед сохранением"),box("review-info",
    label("Вилла",villa),label("Контакт WhatsApp",phone),label("Дата скриншота",defaultDay),label("Часы на скриншоте",offset)));
  const records=[];
  function dateFor(tag){
    if(/^yesterday$|^вчера$/i.test(tag)){const d=new Date(defaultDay.value+"T12:00:00");d.setDate(d.getDate()-1);return dateString(d)}
    const m=tag.match(/^(\d\d?)[.](\d\d?)[.](\d{4})$/);
    return m?m[3]+"-"+m[2].padStart(2,"0")+"-"+m[1].padStart(2,"0"):defaultDay.value;
  }
  function row(m){
    const use=el("input",{type:"checkbox",checked:true,"aria-label":"Сохранить эту реплику"});
    const side=el("select",{},[["in","Риелтор"],["out","Я"],["unknown","Неясно"]].map(x=>option(...x)));side.value=m.direction;
    const d=el("input",{type:"date",value:dateFor(m.day_label)});
    const t=el("input",{type:"time",value:m.time});
    const b=el("textarea",{"aria-label":"Текст сообщения"},m.body);
    const group=box("review-message",box("review-info",el("label",{class:"check"},use,"Сохранить"),label("Кто написал",side),label("Дата сообщения",d),label("Время",t)),b);
    f.append(group);records.push({use,side,d,t,b,tag:m.day_label});
  }
  result.messages.forEach(row);
  defaultDay.onchange=()=>records.forEach(r=>r.d.value=dateFor(r.tag));
  const save=el("button",{class:"primary"},"Сохранить выбранные сообщения");
  f.append(box("row",save,btn("Отменить",()=>{review.replaceChildren();status.textContent=""})));
  f.onsubmit=async e=>{
    e.preventDefault();const messages=[];
    for(const r of records.filter(x=>x.use.checked)){
      if(!r.d.value||!r.t.value||!r.b.value.trim()){status.textContent="Укажи дату, время и текст каждой выбранной реплики.";return}
      messages.push({body:r.b.value.trim(),direction:r.side.value,stamp:r.d.value+"T"+r.t.value+offset.value});
    }
    if(!messages.length){status.textContent="Выбери хотя бы одну реплику.";return}
    save.disabled=true;
    try{const r=await action("screenshot-import",{villa:villa.value,thread:phone.value,messages});notice("Сохранено сообщений: "+r.count+(r.duplicates?". Уже были в журнале: "+r.duplicates:""))}
    catch(e){status.textContent=e.message}finally{save.disabled=false}
  };
  review.replaceChildren(f);
}
