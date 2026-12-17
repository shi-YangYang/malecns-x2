/* The home view is a registered specimen. Its resting animation is presentation only;
 * only observations from a matching model frame can trigger activity flashes. */
import {createBrainLayer,canvasStructure,specimen,project,projectXYZ,pickShell} from "./brain-gl.js";
import {createFlyModel} from "./fly-model.js";
import {createExplorer} from "./atlas-explorer.js";

const KEYS = ["R16_L", "R16_R", "L1L2_L", "L1L2_R"];
// Acid yellow flashes and amber envelopes are measurements, never idle lights.
const SPIKE = [220, 255, 105], CURRENT = [255, 180, 94], OUTLINE = [0, 14, 28];
const clamp = (x, lo, hi) => Math.max(lo, Math.min(hi, x));
const rgba = (c, a) => 'rgba('+c.join(',')+','+clamp(a,0,1)+')';
const tau = Math.PI * 2;
const nativeURL = new URL("/static/atlas.json", import.meta.url);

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
function windowData(atlas, lookup, vncIds, input) {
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
  return {end:input.end_ms, first, span:Math.max(1,input.end_ms-first), levels, mapped, vnc:measured.filter(([,id])=>vncIds.has(id)).length, measured:measured.length};
}

// EM coordinates run from the head toward the cord along +z. View the specimen from -z.
const ATLAS_FRONT_YAW=Math.PI;
// Home composition: central brain in front, cord rising behind it, optic lobes level.
const HOME={yaw:ATLAS_FRONT_YAW-.02,pitch:.636,zoom:1};
// Fit the projected outline, not the full-screen canvas. The wide front view
// tilts the cord slightly back so both lobes fill a 16:9 wall without stretching.
function frameWall(view,shells){
  const wide=clamp((view.width/view.height-1.28)/.5,0,1);
  const pitch=view.pitch+(.39-HOME.pitch)*wide*Math.max(0,Math.cos(view.yaw-HOME.yaw))*Math.cos(view.pitch-HOME.pitch);
  view.cp=Math.cos(pitch);view.sp=Math.sin(pitch);
  const unit={...view,centerX:0,centerY:0,scale:1},point=new Float64Array(3);
  let left=Infinity,top=Infinity,right=-Infinity,bottom=-Infinity;
  for(const {v} of shells){
    for(let i=0;i<v.length;i+=3){
      projectXYZ(v[i],v[i+1],v[i+2],unit,point);
      left=Math.min(left,point[0]);right=Math.max(right,point[0]);
      top=Math.min(top,point[1]);bottom=Math.max(bottom,point[1]);
    }
  }
  // Leave room for the 1.035 breathing peak and the outermost light sprites.
  view.scale=.94*Math.min(view.width/(right-left),view.height/(bottom-top))*view.zoom;
  view.centerX=(view.width-(right+left)*view.scale)/2;
  view.centerY=(view.height-(bottom+top)*view.scale)/2;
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

// Optical stain, not telemetry: select fixed anchors in specimen space and retain
// whole, registered SWC arbors. Never invent positions, nerve paths or motion.
function structuralLight(rows,points,forms,position){
  const names=["central","left","right","vnc"];
  const layers=Object.fromEntries(names.map(k=>[k,{key:k,bins:new Map(),lines:[],runs:[]}]));
  const pools=Array.from({length:8},()=>[]),quota=[16,22,12,4,4,6,6,28];
  function region(i){
    const [x,,,g]=points[i];
    if(g===7)return layers.vnc;
    if(g===0||g===2)return layers.central;
    return g===3||g===5||(g===1&&x<0)?layers.left:layers.right;
  }
  points.forEach(([x,y,z,g],i)=>{
    const layer=region(i),cell=g===7?.022:.032;
    const voxel=[x,y,z].map(v=>Math.floor(v/cell)).join(",");
    const t=forms.get(i),old=layer.bins.get(voxel);
    if(old===undefined||(!forms.get(old)&&t))layer.bins.set(voxel,i);
    if(t?.p?.length>=12&&t.step>0&&t.origin?.length===3)pools[g].push(i);
  });
  pools.forEach((ids,g)=>{
    // Stratify along the cord or across the head instead of favoring one hub.
    const axis=g===7?2:0;
    ids.sort((a,b)=>points[a][axis]-points[b][axis]||rows[a][0]-rows[b][0]);
    const count=Math.min(quota[g],ids.length);
    for(let k=0;k<count;k++){
      const i=ids[Math.floor((k+.5)*ids.length/count)],layer=region(i),{origin,step,p}=forms.get(i);
      const xyz=new Float32Array(p.length/4*3);
      for(let j=0,n=0;j<p.length;j+=4,n+=3)xyz.set(position(
        origin[0]+step*p[j],origin[1]+step*p[j+1],origin[2]+step*p[j+2]),n);
      const start=layer.lines.length;
      for(let j=0;j<p.length;j+=4){
        const parent=p[j+3];if(parent<0)continue;
        const a=parent*3,b=j/4*3;
        layer.lines.push(xyz[a],xyz[a+1],xyz[a+2],xyz[b],xyz[b+1],xyz[b+2]);
      }
      if(layer.lines.length>start)layer.runs.push([start,layer.lines.length]);
    }
  });
  return names.map(k=>{
    const {bins,lines,runs}=layers[k],dots=[];
    for(const i of bins.values())dots.push(points[i][0],points[i][1],points[i][2],forms.get(i)?1:.60);
    return {key:k,dots:new Float32Array(dots),lines:new Float32Array(lines),runs};
  });
}

/** Feed only model windows for this request; clear() starts a new round. */
export async function createAtlas(canvas,url=nativeURL){
  if(!(canvas instanceof HTMLCanvasElement))throw new Error("缺少脑图画布");
  async function json(address){
    const r=await fetch(address,{credentials:"same-origin"});
    if(!r.ok)throw new Error("中枢图谱尚未就绪");return r.json();
  }
  const [head,pack]=await Promise.all([json(url),json(new URL("./morphologies.json",url))]);
  const cns=pack.overview;
  if(head.schema!=="malecns-x2.live-atlas.v1"||pack.schema!=="malecns-x2.morphologies.v1"||
     !cns||cns.schema!=="malecns-x2.cns-overview.v1"||pack.graph_sha256!==head.graph_sha256||
     cns.graph_sha256!==head.graph_sha256||cns.atlas_sha256!==pack.source.atlas_sha256)
    throw new Error("中枢轮廓与神经元图谱不匹配");
  // Head indices stay untouched. The extension uses its own local edge indices.
  const offset=head.nodes.length;
  const a={...head,nodes:head.nodes.concat(cns.nodes),edges:head.edges.concat(cns.edges.map(([i,j,w])=>[offset+i,offset+j,w]))};
  const lookup=new Map(a.nodes.map((r,i)=>[r[0],i])),vncIds=new Set(cns.vnc_spike_ids);
  const model=specimen(cns.shells),nodes=a.nodes.map(r=>[...model.position(r[1],r[2],r[3]),r[4]]);
  const wallShells=document.documentElement.hasAttribute('data-wall')?[...model.detailed,...model.tissue]:null;
  const forms={state:()=>"ready",get:i=>{const id=a.nodes[i]?.[0];return pack.cells[id]??cns.cells[id]??null;}};
  model.light=structuralLight(a.nodes,nodes,forms,model.position);
  canvas.dataset.structuralAnchors=String(model.light.reduce((n,b)=>n+b.dots.length/4,0));
  canvas.dataset.structuralArbors=String(model.light.reduce((n,b)=>n+b.runs.length,0));
  canvas.dataset.vncArbors=String(model.light.find(b=>b.key==="vnc").runs.length);
  const g=canvas.getContext("2d");if(!g)throw new Error("当前浏览器缺少画布支持");
  const supports=KEYS.map((_,i)=>groupSupport(nodes,i));
  const scene=canvas.parentElement,explorer=createExplorer(canvas,a,nodes,project,forms,model.centers);
  const makeSurface=()=>{
    const layer=document.createElement("canvas");layer.className="brain-structure";layer.setAttribute("aria-hidden","true");
    canvas.before(layer);return layer;
  };
  const flyCanvas=canvas.parentElement?.querySelector("#flyPose");
  const fly=flyCanvas?createFlyModel(flyCanvas):null;
  let surface=makeSurface(),layer=createBrainLayer(surface,model);
  const view={...HOME,width:1,height:1,dpr:1,scale:1,cy:1,sy:0,cp:1,sp:0},target={...HOME};
  const homeKey=scene.querySelector('#atlasHome');
  let resize=true,viewDirty=true,alive=true,raf=0,lastDraw=0,pointer=null;
  let frame=null,pending=[],latest=-Infinity,since=0,envelopes=[];
  const reduce=matchMedia("(prefers-reduced-motion: reduce)"),tmp=new Float64Array(3);
  function useFallback(){
    surface.removeEventListener("webglcontextlost",lost);layer?.destroy?.();surface.remove();
    surface=makeSurface();layer=canvasStructure(surface,model);resize=true;viewDirty=true;
    canvas.dataset.renderer="canvas2d";
  }
  function lost(){if(alive){useFallback();draw();}}
  if(layer){canvas.dataset.renderer="webgl";surface.addEventListener("webglcontextlost",lost);}
  else useFallback();
  canvas.dataset.shellCount=String(model.detailed.length);canvas.dataset.vncNodes=String(cns.nodes.length);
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
      // A dark keyline keeps the measured pulse legible across a bright lobe.
      g.strokeStyle=rgba(OUTLINE,.88*alpha);g.lineWidth=5*dot;g.stroke();
      g.strokeStyle=rgba(SPIKE,.95*alpha);g.lineWidth=2.5*dot;g.stroke();
      g.fillStyle=rgba([250,255,213],alpha);g.beginPath();g.arc(x,y,2.4*dot,0,tau);g.fill();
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
      view.cy=Math.cos(view.yaw);view.sy=Math.sin(view.yaw);
      if(wallShells)frameWall(view,wallShells);
      else{
        view.cp=Math.cos(view.pitch);view.sp=Math.sin(view.pitch);
        view.centerX=view.width*.5;view.centerY=view.height*.505;
        view.scale=Math.min(view.width*.60,view.height*.54)*view.zoom;
      }
      if(layer.draw(view)===false){useFallback();fit();layer.draw(view);}
      // The fly mesh faces +z, unlike the atlas; register it before applying the same drag.
      const flyYaw=view.yaw-ATLAS_FRONT_YAW;
      fly?.draw({...view,yaw:flyYaw,cy:Math.cos(flyYaw),sy:Math.sin(flyYaw)});
      explorer?.update(view);envelopes=[];viewDirty=false;
    }
    if(pending.length&&(!frame||now-since>=260)){
      frame=pending.shift();since=now;
      canvas.dataset.signalEndMs=String(frame.end);canvas.dataset.mappedSpikes=String(frame.mapped.length);
      canvas.dataset.sampledSpikes=String(frame.measured);canvas.dataset.vncSampledSpikes=String(frame.vnc);
    }
    g.setTransform(view.dpr,0,0,view.dpr,0,0);g.clearRect(0,0,view.width,view.height);
    if(frame){if(now-since<1280)activity(now);else frame=null;}
    explorer?.vncSignal(!!frame && frame.vnc>0);
    scene.toggleAttribute('data-optics-busy',!!(moving||pointer?.drag||frame||pending.length));
    if(moving||pending.length||frame)draw();else lastDraw=0;
  }
  function draw(){if(alive&&!raf)raf=requestAnimationFrame(render);}
  function poseChanged(){
    scene.setAttribute('data-optics-busy','');
    const yaw=target.yaw-HOME.yaw;
    if(homeKey)homeKey.hidden=Math.abs(Math.atan2(Math.sin(yaw),Math.cos(yaw)))<.008&&
      Math.abs(target.pitch-HOME.pitch)<.008&&Math.abs(target.zoom-HOME.zoom)<.005;
    draw();
  }
  function orient(y,p){target.yaw+=y;target.pitch=clamp(target.pitch+p,-1.45,1.45);poseChanged();}
  function magnify(n){target.zoom=clamp(target.zoom*n,.66,2.25);poseChanged();}
  function home(){
    // Return along the short arc even after multiple complete turns.
    target.yaw=view.yaw+Math.atan2(Math.sin(HOME.yaw-view.yaw),Math.cos(HOME.yaw-view.yaw));
    target.pitch=HOME.pitch;target.zoom=HOME.zoom;poseChanged();
  }
  let tap=null;
  function cancelTap(){if(tap)clearTimeout(tap.timer);tap=null;}
  function resetOverview(){cancelTap();canvas.focus({preventScroll:true});home();}
  homeKey?.addEventListener('click',resetOverview);
  const pinFor=e=>e.target.closest?.(".atlas-pin");
  const onBrain=e=>!explorer?.isOpen && (e.target===canvas||pinFor(e));
  function down(e){
    if(!e.isPrimary||e.button!==0||pointer||!onBrain(e))return;
    const x=e.clientX,y=e.clientY,b=pinFor(e),capture=b||canvas;
    const second=tap && Math.hypot(x-tap.x,y-tap.y)<18;
    // Remember the visible surface at press-down. The resting scale can change
    // phase before release; a drag never needs an expensive triangle pick.
    const hit=b||second?null:specimenPoint(x,y);
    cancelTap();pointer={id:e.pointerId,x,y,startX:x,startY:y,b,capture,hit,second,drag:false,threshold:e.pointerType==="touch"?9:5};
    capture.setPointerCapture(e.pointerId);
  }
  function move(e){
    if(!pointer||pointer.id!==e.pointerId)return;
    if(!pointer.drag && Math.hypot(e.clientX-pointer.startX,e.clientY-pointer.startY)<=pointer.threshold)return;
    pointer.drag=true;canvas.style.cursor="grabbing";
    orient((e.clientX-pointer.x)*.006,(pointer.y-e.clientY)*.006);
    pointer.x=e.clientX;pointer.y=e.clientY;
  }
  function specimenPoint(x,y){
    const r=surface.getBoundingClientRect();
    return r.width&&r.height?{x:(x-r.left)*view.width/r.width,y:(y-r.top)*view.height/r.height,view:{...view}}:null;
  }
  function up(e){
    if(!pointer||pointer.id!==e.pointerId)return;
    const p=pointer;pointer=null;
    if(p.capture.hasPointerCapture(e.pointerId))p.capture.releasePointerCapture(e.pointerId);
    canvas.style.cursor="";if(p.drag)draw();
    if(e.type!=="pointerup"||p.drag||!explorer||Math.hypot(e.clientX-p.startX,e.clientY-p.startY)>p.threshold)return;
    if(p.second){home();return;}
    const point={x:e.clientX,y:e.clientY},k=p.b?.dataset.region??(p.hit&&pickShell(model,p.hit.view,p.hit.x,p.hit.y));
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
    delete canvas.dataset.signalEndMs;delete canvas.dataset.mappedSpikes;delete canvas.dataset.sampledSpikes;delete canvas.dataset.vncSampledSpikes;explorer?.vncSignal(false);draw();
  }
  draw();
  return {
    publicView(){return {graph:a.graph_sha256,pose:[target.yaw,target.pitch,target.zoom],...explorer.publicView()};},
    applyPublicView(s){
      if(s.graph!==a.graph_sha256)return;
      const [yaw,pitch,zoom]=s.pose;
      if(target.yaw!==yaw||target.pitch!==pitch||target.zoom!==zoom){
        Object.assign(target,{yaw,pitch,zoom});poseChanged();
      }
      explorer.applyPublicView(s);
    },
    openNeuron(bodyId){
      if(!alive||!/^\d{1,16}$/.test(bodyId))return false;
      const i=lookup.get(Number(bodyId));
      return i!==undefined&&explorer?.openCell(i)===true;
    },
    setFrame(input){
      const next=windowData(a,lookup,vncIds,input);
      if(!alive||!next||next.end<=latest)return false;
      scene.setAttribute('data-optics-busy','');
      latest=next.end;pending.push(next);if(pending.length>8)pending.shift();draw();return true;
    },clear,
    destroy(){
      alive=false;observer.disconnect();cancelAnimationFrame(raf);
      cancelTap();explorer?.destroy();
      homeKey?.removeEventListener('click',resetOverview);
      for(const [type,fn] of handlers)scene.removeEventListener(type,fn);
      surface.removeEventListener("webglcontextlost",lost);layer.destroy?.();surface.remove();fly?.destroy?.();
    }
  };
}
