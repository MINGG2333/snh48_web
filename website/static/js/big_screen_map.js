
let POINTS = [];
const MSL = {"lat": 31.26698, "lon": 121.49409, "name": "上海 Modern Sky Lab", "address": "虹口区瑞虹路188号 瑞虹天地月亮湾（SNH活动剧场）"};
const XMY = {"lat": 31.258735, "lon": 121.485888, "name": "SNH48星梦剧院（旧剧场）", "address": "虹口区嘉兴路267号"};
const SOURCES = ['上海室内大屏','上海室外','全国购物中心资源PDF','临时标注'];
const SOURCE_COLORS = {'上海室内大屏':'#0ea5e9','上海室外':'#f59e0b','全国购物中心资源PDF':'#10b981','临时标注':'#e11d48'};
const SOURCE_DOCS = {
  '上海室内大屏':'https://feishu.cn/docx/SSx4dYFsNop2ZixAJ0qc5owFned',
  '上海室外':'https://feishu.cn/docx/TExPdj9zBobPVWxH6CncU1ntnuh',
  '全国购物中心资源PDF':'https://feishu.cn/file/PyKjbdDpSomA0Yxx0cIc2H0Nnhg'
};
const CATS = ['室内','室外','地铁站'];
const CAT_COLOR = {'室内':'#2563eb','室外':'#f97316','地铁站':'#7c3aed'};
const CAT_CHAR = {'室内':'内','室外':'外','地铁站':'铁'};
const PRICE_TIER_COLOR = {low:'#16a34a',mid:'#eab308',high:'#ec4899',veryhigh:'#7f1d1d',none:'#9ca3af'};
const PRICE_TIER_LABEL = {low:'≤1000元/天',mid:'1000–3000元/天',high:'3000–5000元/天',veryhigh:'≥5000元/天',none:'未标价/待查'};
function priceTier(p){
  if(p.price_daily===null || p.price_daily===undefined) return 'none';
  const v=Number(p.price_daily);
  if(v<=1000) return 'low';
  if(v<=3000) return 'mid';
  if(v<=5000) return 'high';
  return 'veryhigh';
}
function haversine(lat1,lon1,lat2,lon2){
  const R=6371,toRad=Math.PI/180;
  const dLat=(lat2-lat1)*toRad, dLon=(lon2-lon1)*toRad;
  const a=Math.sin(dLat/2)**2+Math.cos(lat1*toRad)*Math.cos(lat2*toRad)*Math.sin(dLon/2)**2;
  return 2*R*Math.asin(Math.sqrt(a));
}
function esc(s){return String(s??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));}
function imgSrc(s){return String(s||'').replace(/^大屏地图_assets\//,'/static/big-screen-map/assets/');}
const TRAFFIC_SOURCE_LABEL = {
  '上海室内大屏':'上海室内大屏 Word 文档',
  '上海室外':'上海室外 Word 文档',
  '全国购物中心资源PDF':'全国购物中心资源 PDF',
  '临时标注':'临时标注'
};
function trafficEntries(p){
  const raw=p.traffic;
  if(!raw) return [];
  const list=Array.isArray(raw)?raw:[{source:p.source,value:raw,unit:'万人次/周'}];
  return list.filter(e=>e && e.value!=='' && e.value!==null && e.value!==undefined).map(e=>{
    const source=e.source||p.source;
    return {source,label:TRAFFIC_SOURCE_LABEL[source]||source,value:String(e.value),unit:e.unit||'万人次/周'};
  });
}
function trafficSearchText(p){
  return trafficEntries(p).map(e=>`${e.value} ${e.unit} ${e.label} ${e.source}`).join(' ');
}
function trafficDimension(source){
  if(source==='全国购物中心资源PDF') return 'pdf';
  if(source==='上海室内大屏'||source==='上海室内大屏·大内屏'||source==='上海室外') return 'word';
  return '';
}
function trafficValueForDimension(p, dim){
  const entries=trafficEntries(p).filter(e=>trafficDimension(e.source)===dim);
  if(!entries.length) return null;
  const v=Number(entries[0].value);
  return Number.isFinite(v)?v:null;
}
function trafficTierForDimension(p, dim){
  const v=trafficValueForDimension(p, dim);
  if(v===null) return 'none';
  if(v<=20) return 'le20';
  if(v<=30) return '20-30';
  if(v<=40) return '30-40';
  if(v<=60) return '40-60';
  if(v<=80) return '60-80';
  return 'gt80';
}
const TRAFFIC_TIERS = [
  ['all','全部周客流'],['le20','≤20 万/周'],['20-30','20–30 万/周'],['30-40','30–40 万/周'],
  ['40-60','40–60 万/周'],['60-80','60–80 万/周'],['gt80','>80 万/周'],['none','未标注 / 无数据']
];
function initTrafficSelects(){
  for(const id of ['trafficWordSel','trafficPdfSel']){
    const el=document.getElementById(id);
    el.innerHTML=TRAFFIC_TIERS.map(([v,l])=>`<option value="${esc(v)}">${esc(l)}</option>`).join('');
  }
}
function openLightbox(src){document.getElementById('lightboxImg').src=src;document.getElementById('lightbox').style.display='flex';}
function closeLightbox(e){if(e.target.id!=='lightboxImg'){document.getElementById('lightbox').style.display='none';}}
// WGS84 -> GCJ-02 (for AMap tiles)
function _tLat(x,y){let r=-100+2*x+3*y+0.2*y*y+0.1*x*y+0.2*Math.sqrt(Math.abs(x));r+=(20*Math.sin(6*x*Math.PI)+20*Math.sin(2*x*Math.PI))*2/3;r+=(20*Math.sin(y*Math.PI)+40*Math.sin(y/3*Math.PI))*2/3;r+=(160*Math.sin(y/12*Math.PI)+320*Math.sin(y*Math.PI/30))*2/3;return r;}
function _tLon(x,y){let r=300+x+2*y+0.1*x*x+0.1*x*y+0.1*Math.sqrt(Math.abs(x));r+=(20*Math.sin(6*x*Math.PI)+20*Math.sin(2*x*Math.PI))*2/3;r+=(20*Math.sin(x*Math.PI)+40*Math.sin(x/3*Math.PI))*2/3;r+=(150*Math.sin(x/12*Math.PI)+300*Math.sin(x/30*Math.PI))*2/3;return r;}
function wgs84ToGcj02(lat,lon){
  const a=6378245.0, ee=0.00669342162296594323;
  let dLat=_tLat(lon-105.0,lat-35.0), dLon=_tLon(lon-105.0,lat-35.0);
  const radLat=lat/180*Math.PI; let magic=Math.sin(radLat); magic=1-ee*magic*magic; const sqrtMagic=Math.sqrt(magic);
  dLat=(dLat*180)/((a*(1-ee))/(magic*sqrtMagic)*Math.PI);
  dLon=(dLon*180)/(a/sqrtMagic*Math.cos(radLat)*Math.PI);
  return [lat+dLat,lon+dLon];
}
// init map
const map=L.map('map',{zoomControl:true,preferCanvas:true}).setView([31.235,121.475],12);
const canvasRenderer=L.canvas({padding:0.5});
L.tileLayer('https://webrd0{s}.is.autonavi.com/appmaptile?lang=zh_cn&size=1&scale=1&style=8&x={x}&y={y}&z={z}',{
  subdomains:'1234', maxZoom:19, attribution:'&copy; 高德地图'
}).addTo(map);
const MSL_G=wgs84ToGcj02(MSL.lat,MSL.lon);
const mslMarker=L.marker(MSL_G,{zIndexOffset:1000,icon:L.divIcon({className:'',html:'<div class="msl-icon">★</div>',iconSize:[36,36],iconAnchor:[18,18]})}).addTo(map);
mslMarker.bindPopup(`<h3>★ 上海 Modern Sky Lab</h3><div>${esc(MSL.address)}</div><div style="margin-top:5px;color:#6b7280">SNH 活动剧场 · 距离参考中心</div>`);
mslMarker.bindTooltip('上海 Modern Sky Lab（SNH剧场）',{permanent:true,direction:'right',offset:[20,0],className:'msl-tip'});
const XMY_G=wgs84ToGcj02(XMY.lat,XMY.lon);
const xmyMarker=L.marker(XMY_G,{zIndexOffset:900,icon:L.divIcon({className:'',html:'<div class="xmy-icon">旧</div>',iconSize:[30,30],iconAnchor:[15,15]})}).addTo(map);
xmyMarker.bindPopup(`<h3>SNH48星梦剧院（旧剧场）</h3><div>${esc(XMY.address)}</div><div style="margin-top:5px;color:#6b7280">旧剧场 · 参照地点</div>`);
xmyMarker.bindTooltip('SNH48星梦剧院（旧剧场）',{permanent:true,direction:'left',offset:[-18,0],className:'xmy-tip'});
const ringLayer=L.layerGroup().addTo(map);
const rings=[[1,'#e11d48'],[2,'#f97316'],[3,'#eab308'],[5,'#2563eb']];
for(const [km,color] of rings){
  const c=L.circle(MSL_G,{radius:km*1000,color:color,weight:1.2,opacity:.55,fill:false,dashArray:'4 4',interactive:false}).addTo(ringLayer);
  // label at north edge
  L.marker([MSL_G[0] + km/111.2, MSL_G[1]],{interactive:false,icon:L.divIcon({className:'',html:`<div class="ring-label">${km}km</div>`,iconSize:[40,16],iconAnchor:[20,8]})}).addTo(ringLayer);
}
const markersLayer=L.layerGroup().addTo(map);
const lineLayer=L.layerGroup().addTo(map);
const selectedLayer=L.layerGroup().addTo(map);
let selectedKey=null;
const markerByKey={};
// cities
const citySel=document.getElementById('citySel');
function initCitySelect(){
  const cities=[...new Set(POINTS.map(p=>p.city))].sort((a,b)=>a.localeCompare(b,'zh'));
  citySel.innerHTML='<option value="上海市">上海市（默认）</option><option value="__all__">全部城市（含全国 PDF 点位）</option>'+cities.filter(c=>c!=='上海市').map(c=>`<option value="${esc(c)}">${esc(c)}</option>`).join('');
}
// source & category checkboxes
const sourceRow=document.getElementById('sourceRow');
const sourceChecks={};
for(const s of SOURCES){
  const item=document.createElement('span'); item.className='src-item';
  const lbl=document.createElement('label'); lbl.className='chk';
  lbl.innerHTML=`<input type="checkbox" value="${esc(s)}" checked/><span class="tag" style="background:${SOURCE_COLORS[s]}"></span>${esc(s)}`;
  item.appendChild(lbl); sourceChecks[s]=lbl.querySelector('input');
  const docUrl=SOURCE_DOCS[s];
  if(docUrl){
    const a=document.createElement('a');
    a.className='src-doc'; a.href=docUrl; a.target='_blank'; a.rel='noopener';
    a.textContent='云文档 ↗'; a.title=`打开${s}云文档`;
    a.setAttribute('data-track','big_screen_map_source_doc');
    item.appendChild(a);
  }
  sourceRow.appendChild(item);
}
const catRow=document.getElementById('catRow');
const catChecks={};
for(const c of CATS){
  const lbl=document.createElement('label'); lbl.className='chk';
  lbl.innerHTML=`<input type="checkbox" value="${esc(c)}" checked/><span class="tag" style="background:${CAT_COLOR[c]}"></span>${esc(c)}`;
  catRow.appendChild(lbl); catChecks[c]=lbl.querySelector('input');
}
// dedupe/jitter display positions
function assignDisplayCoords(list){
  for(const p of list){ const g=wgs84ToGcj02(p.lat,p.lon); p._glat=g[0]; p._glon=g[1]; }
  const groups={};
  for(const p of list){
    const k=p.lat.toFixed(5)+','+p.lon.toFixed(5);
    (groups[k] ||= []).push(p);
  }
  for(const k in groups){
    const g=groups[k];
    if(g.length===1){g[0]._dlat=g[0]._glat; g[0]._dlon=g[0]._glon;}
    else{
      const radius=0.00022;
      g.forEach((p,i)=>{
        const ang=2*Math.PI*i/g.length;
        p._dlat=p._glat+Math.sin(ang)*radius;
        p._dlon=p._glon+Math.cos(ang)*radius*1.1;
      });
    }
  }
}
// filters
function getFilters(){
  const city=citySel.value;
  const sources=new Set(SOURCES.filter(s=>sourceChecks[s].checked));
  const cats=new Set(CATS.filter(c=>catChecks[c].checked));
  const price=document.getElementById('priceSel').value;
  const trafficWord=document.getElementById('trafficWordSel').value;
  const trafficPdf=document.getElementById('trafficPdfSel').value;
  const q=document.getElementById('search').value.trim().toLowerCase();
  const approxOn=document.getElementById('approxChk').checked;
  return p=>{
    if(city!=='__all__' && p.city!==city) return false;
    if(!sources.has(p.source)) return false;
    if(!cats.has(p.category)) return false;
    if(price!=='all' && priceTier(p)!==price) return false;
    if(trafficWord!=='all' && trafficTierForDimension(p,'word')!==trafficWord) return false;
    if(trafficPdf!=='all' && trafficTierForDimension(p,'pdf')!==trafficPdf) return false;
    if(!approxOn && p.approx) return false;
    if(q){
      const hay=[p.name,p.point,p.address,p.sku||'',p.source,p.price_text,trafficSearchText(p)].join(' ').toLowerCase();
      if(!hay.includes(q)) return false;
    }
    return true;
  };
}
function markerIcon(p){
  const fill=CAT_COLOR[p.category]||'#6b7280';
  const ring=PRICE_TIER_COLOR[priceTier(p)];
  const ch=CAT_CHAR[p.category]||'?';
  const size=26;
  const style=`width:${size}px;height:${size}px;border-radius:50%;background:${fill};border:4px solid ${ring};color:#fff;font-size:11px;font-weight:700;display:flex;align-items:center;justify-content:center;box-shadow:0 1px 4px rgba(0,0,0,.35);opacity:${p.approx?0.55:1};box-sizing:border-box;`;
  return L.divIcon({className:'',html:`<div style="${style}">${ch}</div>`,iconSize:[size,size],iconAnchor:[size/2,size/2],popupAnchor:[0,-14]});
}
function popupHtml(p){
  const dist=haversine(MSL.lat,MSL.lon,p.lat,p.lon);
  const rows=[];
  rows.push(['点位类型',p.category+(p.approx?'（位置近似）':'')]);
  rows.push(['价位',p.price_text]);
  rows.push(['距 Modern Sky Lab',dist.toFixed(2)+' km（直线）']);
  if(p.point) rows.push(['点位',p.point]);
  if(p.address) rows.push(['地址',p.address]);
  if(p.size) rows.push(['尺寸',p.size]);
  if(p.area) rows.push(['可视面积',p.area]);
  for(const t of trafficEntries(p)){
    rows.push(['周客流', `${t.value} ${t.unit}（${t.label}）`]);
  }
  if(p.hours) rows.push(['亮屏时间',p.hours]);
  const srcDoc=SOURCE_DOCS[p.source];
  if(srcDoc){
    rows.push(['来源',{html:`<a class="pop-src-link" href="${esc(srcDoc)}" target="_blank" rel="noopener">${esc(p.source)}（云文档 ↗）</a>`}]);
  }else{
    rows.push(['来源',p.source]);
  }
  let h=`<h3>${esc(p.name)}</h3><div class="pop-grid">`;
  for(const [k,v] of rows){
    const val=(v && typeof v==='object' && v.html) ? v.html : esc(v);
    h+=`<dt>${esc(k)}</dt><dd>${val}</dd>`;
  }
  h+='</div>';
  if(p.note) h+=`<div class="pop-note">${esc(p.note)}</div>`;
  if(p.desc) h+=`<div class="pop-desc"><b>项目介绍：</b>${esc(p.desc)}</div>`;
  if(p.images && p.images.length){
    h+='<div class="pop-imgs">';
    p.images.forEach((src,i)=>{
      h+=`<img class="pop-img" src="${esc(imgSrc(src))}" loading="lazy" onclick="openLightbox(this.src)"/>`;
    });
    h+='</div><div class="pop-img-label">点击图片可放大</div>';
  }
  return h;
}
function popupOptions(){
  const mapEl=document.getElementById('map');
  const mobile=window.matchMedia('(max-width:820px)').matches;
  const mapH=mapEl?mapEl.clientHeight:600;
  const maxHeight=mobile?Math.max(140,Math.min(300,mapH-110)):520;
  const maxWidth=mobile?Math.max(220,Math.min(330,window.innerWidth-40)):380;
  return {maxWidth,maxHeight,offset:[0,-6],autoPanPaddingTopLeft:[10,10],autoPanPaddingBottomRight:[10,10]};
}
function bindPopupTouchScroll(e){
  const mapEl=document.getElementById('map');
  if(mapEl) mapEl.classList.add('popup-open');
  const content=e.popup.getElement()?.querySelector('.leaflet-popup-content');
  if(!content || content.dataset.scrollBound) return;
  content.dataset.scrollBound='1';
  for(const ev of ['touchstart','touchmove','touchend','pointerdown','pointermove','wheel']){
    content.addEventListener(ev,evt=>evt.stopPropagation(),{passive:true});
  }
}
map.on('popupopen',bindPopupTouchScroll);
map.on('popupclose',()=>{const mapEl=document.getElementById('map'); if(mapEl) mapEl.classList.remove('popup-open');});
function render(){
  const filt=getFilters();
  const visible=POINTS.filter(filt);
  // list sorted by distance
  const listData=visible.map(p=>({p,dist:haversine(MSL.lat,MSL.lon,p.lat,p.lon)})).sort((a,b)=>a.dist-b.dist);
  const listEl=document.getElementById('list');
  listEl.innerHTML='';
  document.getElementById('count').textContent=`共 ${listData.length} 个点位 · 按距 Modern Sky Lab 直线距离排序`;
  markersLayer.clearLayers();
  lineLayer.clearLayers();
  for(const k in markerByKey) delete markerByKey[k];
  // cap markers? all good
  for(const {p,dist} of listData){
    const key=p._key || (p._key=p.source+'|'+p.name+'|'+p.point+'|'+p.lat+','+p.lon);
    const m=L.circleMarker([p._dlat,p._dlon],{
      renderer:canvasRenderer, radius:p.approx?7:8,
      fillColor:CAT_COLOR[p.category]||'#6b7280', color:PRICE_TIER_COLOR[priceTier(p)],
      weight:4, opacity:p.approx?0.55:1, fillOpacity:p.approx?0.55:0.95
    });
    m.bindPopup(popupHtml(p),popupOptions());
    m.bindTooltip(`${esc(p.name)}${p.point?' · '+esc(p.point):''}<br/>${esc(p.price_text)} · ${dist.toFixed(2)}km`,{direction:'top',offset:[0,-10],sticky:true});
    m.on('click',()=>selectPoint(p));
    m.addTo(markersLayer);
    markerByKey[key]=m;
    const row=document.createElement('div');
    row.className='item'; row.dataset.key=key;
    const tier=priceTier(p);
    row.innerHTML=`<div class="mk" style="background:${CAT_COLOR[p.category]};border-color:${PRICE_TIER_COLOR[tier]};opacity:${p.approx?0.65:1}">${CAT_CHAR[p.category]||'?'}</div>
      <div class="body"><div class="nm">${esc(p.name)}${p.point?` <span style="font-weight:400;color:#6b7280">· ${esc(p.point)}</span>`:''}</div>
      <div class="meta"><span class="price">${esc(p.price_text)}</span><span class="dist">${dist.toFixed(2)}km</span> · ${esc(p.source)}${p.approx?' · 近似':''}</div></div>`;
    row.addEventListener('click',()=>{
      document.querySelectorAll('.item.active').forEach(e=>e.classList.remove('active'));
      row.classList.add('active');
      map.setView([p._dlat,p._dlon],Math.max(map.getZoom(),15),{animate:false});
      const mk=markerByKey[key]; if(mk) mk.openPopup();
      selectPoint(p);
    });
    listEl.appendChild(row);
  }
  // fit logic: fit on city change, keep view otherwise
  const bounds=L.latLngBounds(visible.map(p=>[p._dlat,p._dlon]));
  bounds.extend(MSL_G);
  if(window._lastCity !== citySel.value){
    window._lastCity = citySel.value;
    if(citySel.value==='上海市') map.setView([31.242,121.478],12);
    else if(visible.length) map.fitBounds(bounds,{padding:[30,30],maxZoom:12});
    else map.setView(MSL_G,12);
  }
}
function fitVisible(){
  const visible=POINTS.filter(getFilters());
  if(!visible.length){map.setView(MSL_G,12);return;}
  const bounds=L.latLngBounds(visible.map(p=>[p._dlat,p._dlon]));
  bounds.extend(MSL_G);
  map.fitBounds(bounds,{padding:[30,30],maxZoom:15});
}
function selectPoint(p){
  const key=p._key || (p._key=p.source+'|'+p.name+'|'+p.point+'|'+p.lat+','+p.lon);
  selectedKey=key;
  document.querySelectorAll('.item').forEach(e=>e.classList.toggle('active',e.dataset.key===key));
  lineLayer.clearLayers();
  selectedLayer.clearLayers();
  L.polyline([MSL_G,[p._dlat,p._dlon]],{color:'#e11d48',weight:2,opacity:.75,dashArray:'5 5',interactive:false}).addTo(lineLayer);
  L.circleMarker([p._dlat,p._dlon],{renderer:canvasRenderer,radius:13,color:'#111827',weight:2,fill:false,opacity:.85,interactive:false}).addTo(selectedLayer);
  const bar=document.getElementById('statusBar');
  const d=haversine(MSL.lat,MSL.lon,p.lat,p.lon).toFixed(2);
  bar.style.display='block';
  bar.innerHTML=`已选：<b>${esc(p.name)}</b> · ${esc(p.price_text)} · 距 Modern Sky Lab 直线 <b>${d} km</b>`;
  if(window._trackEvent){window._trackEvent('click',{action:'big_screen_map_select',category:p.category,source:p.source,distance_km:Number(d)});}
}
window.addEventListener('resize',()=>map.invalidateSize());
function bindControls(){
  for(const el of document.querySelectorAll('#controls input[type=checkbox],#controls select')) el.addEventListener('change',render);
  let searchTimer=null;
  document.getElementById('search').addEventListener('input',()=>{clearTimeout(searchTimer);searchTimer=setTimeout(render,120);});
  document.getElementById('ringsChk').addEventListener('change',e=>{
    if(e.target.checked) ringLayer.addTo(map); else map.removeLayer(ringLayer);
  });
}
async function boot(){
  try{
    const ver=document.getElementById('app')?.dataset.mapVersion||'';
    const res=await fetch('/static/big-screen-map/data.json'+(ver?'?v='+encodeURIComponent(ver):''),{cache:'force-cache'});
    if(!res.ok) throw new Error('HTTP '+res.status);
    POINTS=await res.json();
    initCitySelect();
    initTrafficSelects();
    assignDisplayCoords(POINTS);
    bindControls();
    document.getElementById('fitBtn').addEventListener('click',fitVisible);
    render();
    const ld=document.getElementById('loading'); if(ld) ld.style.display='none';
  }catch(err){
    const ld=document.getElementById('loading');
    if(ld){ld.innerHTML='<div>大屏地图数据加载失败</div><div class="err">请稍后刷新重试。</div>';}
    console.error(err);
  }
}
boot();
