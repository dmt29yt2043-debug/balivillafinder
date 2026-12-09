"use strict";
function areaWidget(initial="",area="",caption=""){
  const node=(tag,text,cls)=>{
    const n=document.createElement(tag);
    if(text)n.textContent=text;if(cls)n.className=cls;return n;
  };
  const element=node("section","","area-widget");
  const canvas=node("canvas");canvas.width=900;canvas.height=907;
  canvas.setAttribute("aria-label","Выбранная зона поиска на побережье Бали");
  const status=node("strong","","area-status"), detail=node("p","","area-detail");
  status.setAttribute("aria-live","polite");
  const form=node("form"), field=node("input"), check=node("button","Проверить точку");
  field.type="text";field.placeholder="Координаты или ссылка Google Maps";field.setAttribute("aria-label",field.placeholder);
  form.append(field,check);element.append(canvas,status,detail,form);
  const ctx=canvas.getContext("2d"), base=new Image();
  let selected=null,revision=0;
  function paint(){
    ctx.setTransform(.5,0,0,.5,0,0);
    ctx.clearRect(0,0,1800,1814);
    if(base.complete&&base.naturalWidth)ctx.drawImage(base,0,0,1800,1814);
    ctx.beginPath();for(const [i,[x,y]] of SearchArea.ring.entries()){if(i)ctx.lineTo(x,y);else ctx.moveTo(x,y)}
    ctx.closePath();ctx.fillStyle="rgba(230,76,36,.07)";ctx.fill();
    if(selected){
      ctx.beginPath();ctx.arc(selected.x,selected.y,17,0,Math.PI*2);ctx.fillStyle="#0a3050";ctx.fill();
      ctx.lineWidth=6;ctx.strokeStyle="#fff";ctx.stroke();
    }
  }
  base.onload=paint;base.src="search-area.png";
  function show(point,source){
    selected=SearchArea.locate(...point);
    const names={inside:"Внутри контура",outside:"За контуром",border:"У границы · уточнить точку виллы"};
    status.textContent=names[selected.state];
    const d=selected.distance<1000?Math.round(selected.distance/10)*10+" м":(selected.distance/1000).toFixed(1)+" км";
    detail.textContent=[source,point.map(x=>x.toFixed(6)).join(", "),"до контура ≈ "+d].filter(Boolean).join(" · ");
    paint();
  }
  async function inspect(value,source){
    const serial=++revision;field.value=value;selected=null;paint();
    let result=SearchArea.parse(value);
    if(result.short && /^https?:$/.test(location.protocol)){
      status.textContent="Проверяем короткую ссылку…";
      try{
        const response=await fetch("/api/action",{method:"POST",headers:{"Content-Type":"application/json"},
          body:JSON.stringify({mode:"work",action:"resolve-pin",data:{url:result.short}})});
        const data=await response.json();
        if(serial!==revision)return;
        if(data.url)result=SearchArea.parse(data.url);
      }catch{if(serial!==revision)return}
    }
    if(result.point){show(result.point,source);return}
    status.textContent=area?"По объявлению · "+area:"Точное место уточняется";
    detail.textContent=value?"Для проверки нужны координаты отмеченного места. Их можно вставить сюда.":"По нажатию на карту можно проверить любую точку.";
  }
  form.onsubmit=e=>{e.preventDefault();inspect(field.value.trim(),"Введённая точка")};
  canvas.onclick=e=>{
    const rect=canvas.getBoundingClientRect();
    const p=SearchArea.toCoords((e.clientX-rect.left)/rect.width*1800,(e.clientY-rect.top)/rect.height*1814);
    ++revision;field.value=p.map(n=>n.toFixed(6)).join(", ");show(p,"На карте");
  };
  inspect(initial,caption);
  return element;
}
const standalone=document.getElementById("area-tool");
if(standalone)standalone.append(areaWidget());
