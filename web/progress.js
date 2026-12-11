"use strict";
const searchStages={
  offline:["Ожидаем проверку в браузере","Прогон открыт. Счётчик обновится, когда очередное объявление будет проверено."],
  dispatch_wait:["Запрос на поиск принят","Задание в очереди этого чата. Проверка HitHouse и Marketplace начнётся, когда чат возьмёт его в работу."],
  dispatch_error:["Не удалось запустить поиск","Codex не подтвердил запуск. Можно снова нажать «Найти новые объявления»."],
  waiting:["Открываем источники","Браузер подключён. Ожидаем следующую проверку источника."],
  searching:["Читаем выдачу Marketplace","Ищем ссылки на объявления."],
  reading:["Проверяем объявление","Читаем описание и сохраняем фотографии."],
  complete:["Проверка партии завершена","Результаты доступны в разделе «Подбор»."],
  source_error:["Не удалось прочитать выдачу",""],
  stopped:["Прогон остановлен","Последние результаты сохранены."],
  demo:["Учебный режим","Он использует сохранённые примеры."]
};
function closeRunDetails(event){
  const details=document.getElementById("run-progress");
  if(!details.open)return;
  if(event.type==="keydown"){
    if(event.key!=="Escape")return;
    details.open=false;
    details.querySelector("summary").focus();
  }else if(!details.contains(event.target)&&!event.target.closest(".scout-tools")){
    details.open=false;
  }
}
document.addEventListener("keydown",closeRunDetails);
document.addEventListener("click",closeRunDetails);
let previousProgress="";
function drawSearchProgress(p){
  const root=document.getElementById("run-progress");
  if(!root||!p)return;
  root.hidden=mode==="demo";
  const signature=JSON.stringify(p);if(previousProgress===signature)return;previousProgress=signature;
  if(!p.run&&p.paused){
    root.dataset.phase="idle";
    document.getElementById("run-report").replaceChildren(el("p",{},"Прогонов пока нет. Здесь появятся результаты поиска."));
    return;
  }
  let [headline,detail]=searchStages[p.phase]||searchStages.waiting;
  if(p.phase==="source_error")detail=p.error||"См. результат проверки каждого источника.";
  if(p.source&&["reading","searching"].includes(p.phase))detail=p.source+" · "+detail;
  if(p.source==="HitHouse App"&&p.phase==="searching"){headline="Читаем ленту HitHouse";detail=(p.areas||[]).join(", ")+" · проверяем объявления и сохраняем фотографии."}
  if(p.phase==="complete"&&p.checked===0)detail="В выбранной выдаче новых ссылок на объявления не оказалось.";
  if(p.phase==="reading"&&p.current){
    const id=p.current.match(/item\/(\d+)/)?.[1];
    detail=[p.source,id?"Объявление №"+id:"","Сохраняем описание и фото."].filter(Boolean).join(" · ");
  }
  if(p.phase==="complete"&&p.checked)detail=(p.checked<p.limit?"Выбранные районы проверены. ":"Достигнут лимит партии. ")+"Результаты в «Подборе». Можно начинать следующий прогон.";
  if(p.phase==="offline"&&p.dispatch==="reading")detail="Давно не было обновлений из браузера. Уже проверенные карточки сохранены.";
  const at=p.updated?new Date(p.updated):null;
  if(at&&!Number.isNaN(at.getTime()))detail+=" Обновлено в "+at.toLocaleTimeString("ru-RU",{timeZone:"Asia/Makassar",hour:"2-digit",minute:"2-digit"})+" по Бали.";
  root.dataset.phase=p.phase;
  const header=box("run-heading",box("run-stage",el("span",{class:"run-dot","aria-hidden":"true"}),el("strong",{},headline)),
    el("span",{class:"run-quantity"},(p.hit?"Marketplace · ":"")+"Проверено "+p.checked+(p.phase==="complete"?"":" из "+p.limit)));
  const segments=p.phase==="complete"?p.checked:p.limit;
  const meter=el("div",{class:"run-meter",role:"progressbar","aria-label":"Проверено объявлений","aria-valuemin":"0","aria-valuemax":segments||1,"aria-valuenow":p.checked});
  meter.hidden=!segments;
  meter.style.gridTemplateColumns="repeat("+Math.max(1,segments)+",minmax(0,1fr))";
  for(let i=0;i<segments;i++)meter.append(el("i",{class:i<p.checked?"done":p.phase==="reading"&&i===p.checked?"current":""}));
  const stats=box("run-stats",...[[p.counts.match,"подходят"],[p.counts.verify,"уточнить"],...(p.counts.yearly?[[p.counts.yearly,"во второй очереди"]]:[]),[p.counts.excluded,"вне условий"],...(p.counts.failed?[[p.counts.failed,"с ошибкой"]]:[])].map(
    ([n,label])=>el("span",{},el("b",{},n), " "+label)));
  const sub=el("p",{class:"run-detail"},detail);
  const report=document.getElementById("run-report");
  report.replaceChildren(header,meter,stats,sub);
  for(const c of p.channels||[])report.append(box("run-detail",el("strong",{},c.title),el("span",{},c.error?" · "+c.error:" · публикаций "+c.scanned+" · добавлено "+c.added)));
  if(p.hit){
    const stage=p.hit.error?p.hit.error:p.hit.done?"Проверка завершена":p.source==="HitHouse App"?"Идёт проверка":p.hit.scanned?"Лента просмотрена":p.finished||p.paused?"Проверка не началась":"В очереди";
    report.append(box("run-detail",el("strong",{},"HitHouse · "+stage),el("span",{}," · в выдаче "+p.hit.scanned+" · добавлено "+p.hit.added+" · совпадений с базой "+(p.hit.posts-p.hit.added))));
  }
}
let pollBusy=false;
async function pollSearchProgress(){
  if(document.hidden||pollBusy||!s)return;
  const requestedMode=mode,seq=++statusSequence;
  if(requestedMode==="demo")return;
  pollBusy=true;
  try{
    const response=await req("/api/run-progress?mode="+requestedMode,{cache:"no-store"});
    if(mode!==requestedMode||seq<appliedStatus)return;
    const {refresh:chat,...p}=response,old=s.search_progress,oldChat=s.refresh;
    appliedStatus=seq;
    // Apply a new interface at the list entrance without interrupting an open card or form.
    if(p.ui_revision&&p.ui_revision!==document.querySelector('meta[name="villa-ui-revision"]').content&&
       tab==="Подбор"&&reviewFilter==="new"&&window.scrollY===0&&
       !document.querySelector("dialog[open],details[open]")&&document.activeElement===document.body&&
       !startRequest&&!refreshRequest){location.reload();return}
    s.search_progress=p;s.paused=p.paused;s.run_id=p.run;drawSearchProgress(p);
    updateRunStatus(p);
    if(chat&&!refreshRequest){s.refresh=chat;renderSync(chat);updateChatButton()}
    const changed=old && (old.run!==p.run||old.paused!==p.paused||old.finished!==p.finished||old.checked!==p.checked||old.channels?.length!==p.channels?.length||old.hit?.posts!==p.hit?.posts);
    const chatDone=chat?.id&&!refreshPending(chat)&&(oldChat?.id!==chat.id||refreshPending(oldChat));
    if(!document.querySelector("dialog[open],#view form:focus-within")&&
       ((changed&&(old.paused!==p.paused||["Подбор","Вся база","Задания"].includes(tab)))||chatDone))await load();
  }catch{
    if(mode===requestedMode){
      const root=document.getElementById("run-progress");
      root.hidden=false;root.dataset.phase="offline";previousProgress="";
      document.getElementById("run-report").replaceChildren(el("strong",{},"Нет связи с панелью"),el("p",{class:"run-detail"},"Пробуем восстановить соединение…"));
    }
  }finally{pollBusy=false}
}
setInterval(pollSearchProgress,2200);
document.addEventListener("visibilitychange",()=>{if(!document.hidden)pollSearchProgress()});
window.addEventListener("pageshow",pollSearchProgress);
window.addEventListener("online",pollSearchProgress);
window.addEventListener("focus",pollSearchProgress);
