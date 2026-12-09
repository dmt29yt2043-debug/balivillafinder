"use strict";
// Pixel coordinates on the owner's 1800 × 1814 north-up screenshot.
// The starred pins at these two coordinates calibrate the local map scale.
const SearchArea = (() => {
  const a = {x:1451,y:1157,lat:-8.650540,lon:115.145013};
  const b = {x:1279,y:1668,lat:-8.667281292623697,lon:115.13935402035713};
  const lonStep=(b.lon-a.lon)/(b.x-a.x), latStep=(b.lat-a.lat)/(b.y-a.y);
  const metresX=lonStep*111320*Math.cos(a.lat*Math.PI/180), metresY=-latStep*111320;
  // Short gaps where pen strokes met are closed between the nearest ends.
  const ring=[[600,277],[618,277],[650,299],[677,331],[711,365],[770,420],[834,470],
    [920,530],[971,555],[1025,579],[1060,590],[1112,608],[1176,640],[1305,700],
    [1439,770],[1581,841],[1622,857],[1618,915],[1603,980],[1581,1050],[1550,1120],
    [1498,1220],[1451,1320],[1419,1400],[1382,1500],[1347,1590],[1324,1635],
    [1298,1668],[1256,1720],[1227,1752],[1177,1765],[1158,1750],[1141,1720],
    [1117,1689],[1093,1668],[1052,1635],[992,1590],[859,1500],[708,1400],
    [589,1320],[441,1220],[404,1198],[386,1192],[381,1120],[376,1050],[374,980],
    [375,965],[391,915],[405,859],[424,770],[438,700],[449,640],[457,590],[469,530],
    [484,470],[496,436],[504,420],[519,400],[541,380],[554,365],[575,330],[585,310]];
  const bufferMetres=100;
  function toMap(lat,lon){return [a.x+(lon-a.lon)/lonStep,a.y+(lat-a.lat)/latStep]}
  function toCoords(x,y){return [a.lat+(y-a.y)*latStep,a.lon+(x-a.x)*lonStep]}
  function locate(lat,lon){
    const [x,y]=toMap(lat,lon);
    let inside=false, distance=Infinity;
    for(let i=0,j=ring.length-1;i<ring.length;j=i++){
      const [x1,y1]=ring[j], [x2,y2]=ring[i];
      if((y1>y)!==(y2>y) && x<(x2-x1)*(y-y1)/(y2-y1)+x1)inside=!inside;
      const vx=(x2-x1)*metresX, vy=(y2-y1)*metresY;
      const dx=(x-x1)*metresX, dy=(y-y1)*metresY;
      const t=Math.max(0,Math.min(1,(dx*vx+dy*vy)/(vx*vx+vy*vy)));
      distance=Math.min(distance,Math.hypot(dx-t*vx,dy-t*vy));
    }
    return {x,y,lat,lon,inside,distance,state:distance<=bufferMetres?"border":inside?"inside":"outside"};
  }
  function coordinatePair(s){
    const match=s.trim().match(/^(-?\d{1,2}(?:\.\d+)?)\s*[,;]\s*(-?\d{1,3}(?:\.\d+)?)$/);
    if(!match)return null;
    const lat=Number(match[1]), lon=Number(match[2]);
    return Math.abs(lat)<=90 && Math.abs(lon)<=180?[lat,lon]:null;
  }
  const short=u=>u.protocol==="https:"&&(u.hostname==="maps.app.goo.gl" || u.hostname==="goo.gl"&&u.pathname.startsWith("/maps/"));
  function parse(text){
    const urls=String(text).match(/https?:\/\/[^\s<>]+/g)||[];
    let mapLink;
    for(const raw of urls){
      let u;try{u=new URL(raw.replace(/[.,;)]+$/,""))}catch{continue}
      if(u.username||u.password)continue;
      if(short(u))return {short:u.href,url:u.href};
      if(!["www.google.com","google.com","maps.google.com","maps.google.co.id","www.google.co.id","maps.apple.com"].includes(u.hostname))continue;
      if(!/^\/maps(?:\/|$)/.test(u.pathname)&&!u.hostname.startsWith("maps."))continue;
      mapLink=mapLink||u.href;
      let path;try{path=decodeURIComponent(u.pathname)}catch{continue}
      const place=path.match(/!3d(-?\d+(?:\.\d+)?)!4d(-?\d+(?:\.\d+)?)/);
      const numericPlace=path.match(/\/maps\/(?:place|search)\/(-?\d+\.\d+[,;+ ]+\s*-?\d+\.\d+)(?:\/|$)/);
      const fields=[place?place[1]+","+place[2]:"",u.searchParams.get("query"),u.searchParams.get("q"),
        u.searchParams.get("destination"),u.searchParams.get("coordinate"),numericPlace?.[1]?.replace(/\+/g," ")];
      for(const f of fields){const point=coordinatePair(f||"");if(point)return {point,url:u.href}}
    }
    // The @lat,lon in a Maps URL may refer only to the camera position.
    const plain=String(text).replace(/https?:\/\/\S+/g,"");
    const m=plain.match(/(?:^|[^.\d-])(-?\d{1,2}\.\d{3,})\s*[,;]\s*(-?\d{1,3}\.\d{3,})(?![.\d])/);
    const point=coordinatePair(plain)||(m&&coordinatePair(m[1]+","+m[2]));
    return {...(point?{point}:{}),...(mapLink?{url:mapLink}:{})};
  }
  return {locate,parse,toCoords,ring,bufferMetres};
})();
if(typeof module!=="undefined")module.exports=SearchArea;
