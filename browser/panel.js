"use strict";
window.addEventListener("message",e=>{
  if(e.source===window&&e.origin===location.origin&&e.data?.type==="villa-panel-wake")
    chrome.runtime.sendMessage({op:"wake"}).catch(()=>{});
});
