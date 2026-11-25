/* Offline MaleCNS atlas. No idle activity generator. Static edges are measured
 * connectivity between representative positions, not reconstructed axons.
 * The colored envelopes are group aggregates; only explicitly reported body
 * IDs are individually lit. See atlas.json for provenance and CC BY 4.0. */
import {createBrainLayer} from "./brain-gl.js";
import {createFlyModel} from "./fly-model.js";
import {createExplorer} from "./atlas-explorer.js";

const KEYS = ["R16_L", "R16_R", "L1L2_L", "L1L2_R"];
// The cool structural layers are always still. Mint and apricot are reserved
// for activity in an incoming measurement, not decoration on the idle atlas.
const COLORS = [[200, 199, 255], [110, 210, 247], [218, 182, 255], [162, 227, 255],
                [162, 227, 255], [161, 172, 255], [161, 172, 255]];
const SPIKE = [111, 255, 197], CURRENT = [255, 186, 130];
const clamp = (x, lo, hi) => Math.max(lo, Math.min(hi, x));
const rgba = (c, a) => 'rgba('+c.join(',')+','+clamp(a,0,1)+')';
const tau = Math.PI * 2;
const nativeURL = new URL("./atlas.json", import.meta.url);

function hull(points) {
  if (points.length < 3) return [];
  const sorted = points.slice().sort((a,b)=>a[0]-b[0] || a[1]-b[1]);
  const cross = (a,b,c) => (b[0]-a[0])*(c[1]-a[1])-(b[1]-a[1])*(c[0]-a[0]);
  const half = arr => {
    const side = [];
    for (const p of arr) {
      while (side.length >= 2 && cross(side[side.length-2], side[side.length-1], p) <= 0) side.pop();
      side.push(p);
    }
    side.pop(); return side;
  };
  return [...half(sorted), ...half(sorted.reverse())];
}
function polygon(ctx, points) {
  ctx.beginPath();
  if (points.length) { ctx.moveTo(...points[0]); for (let i=1;i<points.length;i++) ctx.lineTo(...points[i]); }
  ctx.closePath();
}

// These timestamps come from the brain clock, not the direction requested by the player.
function windowData(atlas, lookup, input) {
  if (!input || input.graph_sha256 !== atlas.graph_sha256 || !Number.isFinite(input.end_ms)) return null;
  const samples = Array.isArray(input.sample_time_ms_body_id) ? input.sample_time_ms_body_id : [];
  const measured = samples.filter(pair => Array.isArray(pair) && Number.isFinite(pair[0]) &&
                                  pair[0]<=input.end_ms && Number.isSafeInteger(pair[1]));
  const mapped = measured.filter(pair=>lookup.has(pair[1])).map(([t,id])=>[t,lookup.get(id)]);
  const levels = KEYS.map(k=>{
    const n = input.group_spikes?.[k], current = input.group_current?.[k];
    const perCell = (Number.isFinite(n) && n>=0 ? n : 0)/Math.max(1,atlas.group_sizes[k]);
    const magnitude = Number.isFinite(current) ? Math.abs(current) : 0;
    return {spike:perCell/(0.55+perCell), current:magnitude/(4+magnitude)};
  });
  const first=mapped.reduce((t,p)=>Math.min(t,p[0]),input.end_ms);
  return {end:input.end_ms, first, span:Math.max(1,input.end_ms-first), levels, mapped, measured:measured.length};
}

// The atlas, the measured activity and the fly all look through the same camera.
const HOME={yaw:.28,pitch:.44,zoom:1};
function project([x,y,z],v,out,offset=0){
  return projectXYZ(x,y,z,v,out,offset);
}
function projectXYZ(x,y,z,v,out,offset=0){
  const side=x*v.cy+z*v.sy,depth=-x*v.sy+z*v.cy;
  const up=y*v.cp-depth*v.sp,front=y*v.sp+depth*v.cp,k=v.scale/(1-.14*front);
  out[offset]=v.width*.5+side*k;out[offset+1]=v.height*.505-up*k;out[offset+2]=front;
  return out;
}
// Fast, fixed-detail fallback for browsers without WebGL (also used after a context loss).
function canvasStructure(canvas,nodes,edges){
  const g=canvas.getContext("2d");if(!g)throw new Error("当前浏览器缺少画布支持");
  const coords=new Float32Array(nodes.length*3), batches=Array.from({length:28},()=>[]);
  const tone=batches.map((_,i)=>rgba(COLORS[i%7],.36+Math.floor(i/7)*.18));
  const glow=document.createElement("canvas");glow.width=glow.height=32;
  const b=glow.getContext("2d"),grad=b.createRadialGradient(16,16,0,16,16,16);
  grad.addColorStop(0,"#aabfff78");grad.addColorStop(.36,"#839ce72b");grad.addColorStop(1,"#718bef00");
  b.fillStyle=grad;b.fillRect(0,0,32,32);
  let arbors=null;
  const branchPoint=new Float64Array(3);
  return {setArbors(lines){arbors=lines;},draw(v){
    g.setTransform(v.dpr,0,0,v.dpr,0,0);g.clearRect(0,0,v.width,v.height);
    for(const batch of batches)batch.length=0;
    for(let i=0;i<nodes.length;i++){
      const j=3*i;project(nodes[i],v,coords,j);
      const layer=clamp(Math.floor(2.1+coords[j+2]*3.5),0,3),group=nodes[i][3];
      if(group<3 || i%3===0)batches[layer*7+group].push(j);
    }
    g.beginPath();
    for(const [a,b] of edges){g.moveTo(coords[a*3],coords[a*3+1]);g.lineTo(coords[b*3],coords[b*3+1]);}
    g.lineWidth=clamp(v.scale*.0018,.65,1.1);g.strokeStyle="rgba(148,172,249,.22)";g.stroke();
    if(arbors){
      g.beginPath();
      for(let j=0;j<arbors.length;j+=6){
        projectXYZ(arbors[j],arbors[j+1],arbors[j+2],v,branchPoint);g.moveTo(branchPoint[0],branchPoint[1]);
        projectXYZ(arbors[j+3],arbors[j+4],arbors[j+5],v,branchPoint);g.lineTo(branchPoint[0],branchPoint[1]);
      }
      g.lineWidth=.85;g.strokeStyle="rgba(175,202,255,.51)";g.stroke();
    }
    const r=clamp(v.scale*.029,6,19);
    for(let j=0;j<coords.length;j+=3*17)g.drawImage(glow,coords[j]-r,coords[j+1]-r,2*r,2*r);
    for(let i=0;i<batches.length;i++){
      const depth=Math.floor(i/7),size=clamp(v.scale/425,.7,1.7)*(.86+depth*.48);
      g.fillStyle=tone[i];g.beginPath();
      for(const j of batches[i])g.rect(coords[j]-size/2,coords[j+1]-size/2,size,size);
      g.fill();
    }
  }};
}
// At whole-brain scale show a fixed selection of *complete display trees*.
// Re-register them in specimen voxels; never attach a generic tree to a soma dot.
function landmarkArbors(atlas,cells,mid,extent){
  const bins=Array.from({length:7},()=>[]),lines=[];
  for(const row of atlas.nodes){
    const tree=cells[row[0]];
    if(tree?.p?.length>=12 && tree.origin?.length===3 && tree.step>0)bins[row[4]].push(tree);
  }
  const quotas=[15,18,12,5,5,7,7];
  let count=0;
  bins.forEach((trees,g)=>{
    const n=Math.min(quotas[g],trees.length);
    for(let s=0;s<n;s++){
      const {p,origin,step}=trees[Math.floor((s+.5)*trees.length/n)];
      const vertex=i=>lines.push((mid[0]-(origin[0]+p[i]*step))/extent,
        (mid[1]-(origin[1]+p[i+1]*step))/extent,((origin[2]+p[i+2]*step)-mid[2])/extent);
      for(let j=0;j<p.length;j+=4){const parent=p[j+3];if(parent<0)continue;vertex(4*parent);vertex(j);}
      count++;
    }
  });
  return {lines:new Float32Array(lines),count};
}
// Support points of the trimmed 3-D samples bound a group statistic. Find them
// once, not by sorting thousands of points on each move; no fabricated cells.
function groupSupport(nodes,k){
  const group=nodes.filter(p=>p[3]===k+3);
  const limits=[0,1,2].map(d=>{
    const a=group.map(p=>p[d]).sort((l,r)=>l-r);
    return [a[Math.floor((a.length-1)*.015)],a[Math.ceil((a.length-1)*.985)]];
  });
  const trimmed=group.filter(p=>limits.every(([a,b],d)=>a<=p[d] && p[d]<=b));
  const support=new Set();
  for(let j=0;j<64;j++){
    const y=1-2*(j+.5)/64,r=Math.sqrt(1-y*y),az=j*2.39996323,x=r*Math.cos(az),z=r*Math.sin(az);
    let best=-Infinity,point=null;
    for(const p of trimmed){const dot=p[0]*x+p[1]*y+p[2]*z;if(dot>best){best=dot;point=p;}}
    if(point)support.add(point);
  }
  return [...support];
}

/** Feed only model windows for this request; clear() starts a new round. */
export async function createAtlas(canvas,url=nativeURL){
  if(!(canvas instanceof HTMLCanvasElement))throw new Error("缺少脑图画布");
  const response=await fetch(url,{credentials:"same-origin"});
  if(!response.ok)throw new Error("脑图数据尚未就绪");
  const a=await response.json();
  if(a.schema!=="malecns-x2.live-atlas.v1" || !/^[a-f0-9]{64}$/.test(a.graph_sha256) || !a.nodes.length)
    throw new Error("脑图数据格式不符");
  const g=canvas.getContext("2d");if(!g)throw new Error("当前浏览器缺少画布支持");
  const lookup=new Map(a.nodes.map((r,i)=>[r[0],i]));
  const [lo,hi]=a.bounds,mid=lo.map((n,i)=>(n+hi[i])/2),extent=Math.max(...hi.map((n,i)=>n-lo[i]))/2;
  // In source voxels the left lamina has the larger x. Keep all three axes isotropic.
  const nodes=a.nodes.map(r=>[(mid[0]-r[1])/extent,(mid[1]-r[2])/extent,(r[3]-mid[2])/extent,r[4]]);
  const major=[0,3,4].map(k=>{
    const ps=nodes.filter(p=>p[3]===k);
    return [0,1,2].map(d=>ps.reduce((sum,p)=>sum+p[d],0)/ps.length);
  });
  const supports=KEYS.map((_,i)=>groupSupport(nodes,i));
  const download=new AbortController();
  let formsState="loading",cells=null,arbors=null;
  const forms={state:()=>formsState,get:i=>cells?.[a.nodes[i]?.[0]]??null};
  const scene=canvas.parentElement,explorer=createExplorer(canvas,a,nodes,project,forms);
  const makeSurface=()=>{
    const layer=document.createElement("canvas");layer.className="brain-structure";layer.setAttribute("aria-hidden","true");
    canvas.before(layer);return layer;
  };
  const flyCanvas=canvas.parentElement?.querySelector("#flyPose");
  const fly=flyCanvas?createFlyModel(flyCanvas):null;
  let surface=makeSurface(),layer=createBrainLayer(surface,nodes,a.edges);
  const view={...HOME,width:1,height:1,dpr:1,scale:1,cy:1,sy:0,cp:1,sp:0},target={...HOME};
  let resize=true,viewDirty=true,alive=true,raf=0,lastDraw=0,pointer=null;
  let frame=null,pending=[],latest=-Infinity,since=0,envelopes=[];
  const reduce=matchMedia("(prefers-reduced-motion: reduce)"),tmp=new Float64Array(3);
  function useFallback(){
    surface.removeEventListener("webglcontextlost",lost);layer?.destroy?.();surface.remove();
    surface=makeSurface();layer=canvasStructure(surface,nodes,a.edges);resize=true;viewDirty=true;
    if(arbors)layer.setArbors(arbors);
    canvas.dataset.renderer="canvas2d";
  }
  function lost(){if(alive){useFallback();draw();}}
  if(layer){canvas.dataset.renderer="webgl";surface.addEventListener("webglcontextlost",lost);}
  else useFallback();
  if(!canvas.hasAttribute("tabindex"))canvas.tabIndex=0;
  canvas.dataset.atlasNodes=String(nodes.length);canvas.dataset.graphSha256=a.graph_sha256;
  function fit(){
    const r=canvas.getBoundingClientRect();
    view.width=Math.max(1,Math.round(r.width));view.height=Math.max(1,Math.round(r.height));
    view.dpr=Math.min(2,devicePixelRatio||1);
    for(const c of [surface,canvas]){
      const w=Math.round(view.width*view.dpr),h=Math.round(view.height*view.dpr);
      if(c.width!==w)c.width=w;if(c.height!==h)c.height=h;
    }
    resize=false;viewDirty=true;
  }
  function labels(){
    if(view.width<=270||view.height<=125)return;
    const cx=project(major[0],view,tmp)[0],size=clamp(view.width*.017,12,17);
    g.font='500 '+size+'px system-ui, sans-serif';g.textAlign="center";
    for(let i=1;i<=2;i++){
      const [x,y]=project(major[i],view,tmp),sign=x<cx?-1:1;
      const tx=clamp(x+sign*clamp(view.width*.072,25,75),32,view.width-32),ty=clamp(y+view.height*.20,24,view.height-24);
      const name=i===1?"左视叶":"右视叶";g.lineWidth=1;g.strokeStyle="rgba(173,202,235,.52)";g.beginPath();
      g.moveTo(x,y+6);g.lineTo(tx-sign*9,ty-size);g.lineTo(tx,ty-size);g.stroke();
      g.lineWidth=3;g.strokeStyle="#10192f";g.strokeText(name,tx,ty+4);g.fillStyle="#d4e1f5";g.fillText(name,tx,ty+4);
    }
  }
  function activity(now){
    const ms=now-since,fade=clamp((1280-ms)/240,0,1);
    frame.levels.forEach((l,k)=>{
      if(Math.max(l.spike,l.current)<.002)return;
      const outline=envelopes[k]??=hull(supports[k].map(p=>{const [x,y]=project(p,view,tmp);return [x,y];}));
      if(!outline.length)return;
      for(const [v,color] of [[l.spike,SPIKE],[l.current,CURRENT]]){
        if(v<.002)continue;
        polygon(g,outline);g.fillStyle=rgba(color,.16*v*fade);g.fill();
        g.lineWidth=1.1;g.strokeStyle=rgba(color,.87*v*fade);g.stroke();
      }
    });
    for(const [t,i] of frame.mapped){
      const age=(ms-(reduce.matches?0:(t-frame.first)/frame.span*180))/1000;
      if(age<0 || age>1.05)continue;
      const [x,y]=project(nodes[i],view,tmp),alpha=reduce.matches?.78:1-age/1.05,dot=clamp(view.scale/380,.85,1.5);
      g.fillStyle=rgba(SPIKE,.22*alpha);g.beginPath();g.arc(x,y,(reduce.matches?6:4+age*13)*dot,0,tau);g.fill();
      g.strokeStyle=rgba(SPIKE,.95*alpha);g.lineWidth=1.6*dot;g.stroke();
      g.fillStyle=rgba([235,255,247],alpha);g.beginPath();g.arc(x,y,2.4*dot,0,tau);g.fill();
    }
  }
  function render(now){
    raf=0;if(!alive)return;
    if(resize)fit();
    // Pointer events only change a target. Coalesce them into one refresh and
    // damp by elapsed time, so a 120 Hz panel and a 60 Hz panel feel alike.
    const dt=lastDraw?clamp(now-lastDraw,1,50):16,blend=reduce.matches?1:-Math.expm1(-dt/25);
    lastDraw=now;let moving=false;
    for(const key of ["yaw","pitch","zoom"]){
      const delta=target[key]-view[key];
      if(delta===0)continue;
      viewDirty=true;
      if(Math.abs(delta)<.00024||blend===1)view[key]=target[key];else{view[key]+=delta*blend;moving=true;}
    }
    if(viewDirty){
      view.cy=Math.cos(view.yaw);view.sy=Math.sin(view.yaw);view.cp=Math.cos(view.pitch);view.sp=Math.sin(view.pitch);
      view.scale=Math.min(view.width*.455,view.height*.81)*view.zoom;
      if(layer.draw(view)===false){useFallback();fit();layer.draw(view);}
      fly?.draw(view);explorer?.update(view);envelopes=[];viewDirty=false;
    }
    if(pending.length&&(!frame||now-since>=260)){
      frame=pending.shift();since=now;
      canvas.dataset.signalEndMs=String(frame.end);canvas.dataset.mappedSpikes=String(frame.mapped.length);
      canvas.dataset.sampledSpikes=String(frame.measured);
    }
    g.setTransform(view.dpr,0,0,view.dpr,0,0);g.clearRect(0,0,view.width,view.height);
    if(frame){if(now-since<1280)activity(now);else frame=null;}
    if(!explorer)labels();
    if(moving||pending.length||frame)draw();else lastDraw=0;
  }
  function draw(){if(alive&&!raf)raf=requestAnimationFrame(render);}
  function orient(y,p){target.yaw+=y;target.pitch=clamp(target.pitch+p,-1.45,1.45);draw();}
  function magnify(n){target.zoom=clamp(target.zoom*n,.66,2.25);draw();}
  function home(){
    // Return along the short arc even after multiple complete turns.
    target.yaw=view.yaw+Math.atan2(Math.sin(HOME.yaw-view.yaw),Math.cos(HOME.yaw-view.yaw));
    target.pitch=HOME.pitch;target.zoom=HOME.zoom;draw();
  }
  let tap=null;
  function cancelTap(){if(tap)clearTimeout(tap.timer);tap=null;}
  const pinFor=e=>e.target.closest?.(".atlas-pin");
  const onBrain=e=>!explorer?.isOpen && (e.target===canvas||pinFor(e));
  function down(e){
    if(!e.isPrimary||e.button!==0||pointer||!onBrain(e))return;
    const x=e.clientX,y=e.clientY,b=pinFor(e),capture=b||canvas;
    const second=tap && Math.hypot(x-tap.x,y-tap.y)<18;
    cancelTap();pointer={id:e.pointerId,x,y,startX:x,startY:y,b,capture,second,drag:false,threshold:e.pointerType==="touch"?9:5};
    capture.setPointerCapture(e.pointerId);
  }
  function move(e){
    if(!pointer||pointer.id!==e.pointerId)return;
    if(!pointer.drag && Math.hypot(e.clientX-pointer.startX,e.clientY-pointer.startY)<=pointer.threshold)return;
    pointer.drag=true;canvas.style.cursor="grabbing";
    orient((e.clientX-pointer.x)*.006,(pointer.y-e.clientY)*.006);
    pointer.x=e.clientX;pointer.y=e.clientY;
  }
  function up(e){
    if(!pointer||pointer.id!==e.pointerId)return;
    const p=pointer;pointer=null;
    if(p.capture.hasPointerCapture(e.pointerId))p.capture.releasePointerCapture(e.pointerId);
    canvas.style.cursor="";
    if(e.type!=="pointerup"||p.drag||!explorer||Math.hypot(e.clientX-p.startX,e.clientY-p.startY)>p.threshold)return;
    if(p.second){home();return;}
    const point={x:e.clientX,y:e.clientY},k=p.b?.dataset.region??explorer.pick(point,e.pointerType==="touch");
    if(p.b){explorer.openRegion(k,point,p.b);return;}
    // Leave a short double-tap window on the cloud; pinned region buttons open immediately.
    tap={...point,timer:setTimeout(()=>{tap=null;if(k)explorer.openRegion(k,point,null);},280)};
  }
  function dbl(e){if(onBrain(e)){cancelTap();home();}}
  function wheel(e){if(!onBrain(e))return;cancelTap();e.preventDefault();magnify(Math.exp(-clamp(e.deltaY,-500,500)*.0017));}
  function key(e){
    if(e.target!==canvas||explorer?.isOpen)return;
    cancelTap();
    switch(e.key){
      case "ArrowRight":orient(.12,0);break;case "ArrowLeft":orient(-.12,0);break;
      case "ArrowUp":orient(0,.12);break;case "ArrowDown":orient(0,-.12);break;
      case "+":case "=":magnify(1.12);break;case "-":magnify(1/1.12);break;
      case "Home":home();break;default:return;
    }e.preventDefault();
  }
  const handlers=[["pointerdown",down],["pointermove",move],["pointerup",up],["pointercancel",up],
    ["lostpointercapture",up],["wheel",wheel,{passive:false}],["dblclick",dbl],["keydown",key]];
  for(const h of handlers)scene.addEventListener(...h);
  const observer=new ResizeObserver(()=>{resize=true;draw();});observer.observe(canvas);
  function clear(){
    latest=-Infinity;frame=null;pending.length=0;
    delete canvas.dataset.signalEndMs;delete canvas.dataset.mappedSpikes;delete canvas.dataset.sampledSpikes;draw();
  }
  draw();
  // Load once without delaying first paint, camera interaction or model events.
  async function loadForms(){
    try{
      const r=await fetch(new URL("./morphologies.json",import.meta.url),{signal:download.signal,credentials:"same-origin"});
      if(!r.ok)throw new Error("形态数据未载入");
      const m=await r.json();
      if(m.schema!=="malecns-x2.morphologies.v1"||m.graph_sha256!==a.graph_sha256||!m.cells||Array.isArray(m.cells))throw new Error("形态数据不匹配");
      if(!alive)return;
      cells=m.cells;formsState="ready";
      const sample=landmarkArbors(a,cells,mid,extent);arbors=sample.lines;layer.setArbors(arbors);
      canvas.dataset.arborCount=String(sample.count);viewDirty=true;draw();
    }catch{if(!alive)return;formsState="error";cells=null;}
    explorer?.formsChanged();
  }
  loadForms();
  return {
    setFrame(input){
      const next=windowData(a,lookup,input);
      if(!alive||!next||next.end<=latest)return false;
      latest=next.end;pending.push(next);if(pending.length>8)pending.shift();draw();return true;
    },clear,
    destroy(){
      alive=false;download.abort();observer.disconnect();cancelAnimationFrame(raf);
      cancelTap();explorer?.destroy();
      for(const [type,fn] of handlers)scene.removeEventListener(type,fn);
      surface.removeEventListener("webglcontextlost",lost);layer.destroy?.();surface.remove();fly?.destroy?.();
    }
  };
}
