"use strict";
const form=document.querySelector("form"),field=form.querySelector("textarea"),output=document.querySelector("[role=status]");
const run=new URLSearchParams(location.search).get("run");
const action=form.dataset.action||"hit-import";
form.onsubmit=async event=>{
  event.preventDefault();form.querySelector("button").disabled=true;output.textContent="Сохраняем…";
  try{
    const data={...JSON.parse(field.value),run};
    const response=await fetch("/api/action",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({mode:"work",action,data})});
    const result=await response.json();
    if(!response.ok)throw Error(result.error||"Прогон остановлен или завершён");
    field.value="";output.textContent="Сохранено · "+JSON.stringify(result);
  }catch(e){output.textContent="Ошибка · "+e.message}
  finally{form.querySelector("button").disabled=false}
};
