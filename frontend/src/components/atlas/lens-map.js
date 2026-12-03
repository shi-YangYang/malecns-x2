import { english } from '../../shared/locale-copy.js';
import { t } from '../../shared/locale.js';
/* The regional cloud uses source coordinates. Insets are individual portraits,
 * not measured arbor sizes at this scale. Connectivity stays separate from
 * the selected neuron's 3-D structure; neither is an activity animation. */
import {message} from "../shared/message.js";
import {createArborSurface,drawNeuron,neuronGeometry,restingPose} from "./neurite-view.js";
const TAU=2*Math.PI;
const clamp=(n,a,b)=>Math.max(a,Math.min(b,n));
const rgba=(rgb,a)=>'rgba('+rgb.join(',')+','+a+')';
const mix=(c,d,t)=>c.map((v,i)=>Math.round(v+(d[i]-v)*t));
const ice=[229,242,245],shadow=[95,145,137];
function color(value){
  const h=(value||'').replace(/^#/,'');
  if(!/^[\da-f]{6}$/i.test(h))return [165,216,196];
  return [0,2,4].map(i=>parseInt(h.slice(i,i+2),16));
}
function line(g,x,y,X,Y){g.moveTo(x,y);g.lineTo(X,Y);}
function circle(g,x,y,r,fill){g.fillStyle=fill;g.beginPath();g.arc(x,y,r,0,TAU);g.fill();}
function arc(g,x,y,r,a,b){g.beginPath();g.arc(x,y,r,a,b);g.stroke();}
function glow(g,x,y,r,c,a){
  const light=g.createRadialGradient(x,y,0,x,y,r);
  light.addColorStop(0,rgba(c,a));light.addColorStop(.38,rgba(c,a*.34));light.addColorStop(1,rgba(c,0));
  g.fillStyle=light;g.fillRect(x-r,y-r,2*r,2*r);
}
function plate(g,w,h,tint){
  // The slide is lit from its rim, not through the data. Keep its middle dark
  // so a structural fiber and an actual stimulus never compete with the finish.
  const bg=g.createLinearGradient(0,0,w*.64,h);
  bg.addColorStop(0,'#142943');bg.addColorStop(.42,'#0d1b2e');bg.addColorStop(1,'#080f1c');
  g.fillStyle=bg;g.fillRect(0,0,w,h);
  glow(g,w*.27,-h*.26,Math.max(w*.55,h*.84),[77,169,245],.065);
  const tick=clamp(Math.round(w/13),24,45);
  g.strokeStyle=rgba(tint,.046);g.lineWidth=.65;g.beginPath();
  for(let x=(w*.5)%tick;x<w;x+=tick)line(g,x,0,x,h);
  for(let y=(h*.5)%tick;y<h;y+=tick)line(g,0,y,w,y);
  g.stroke();
  // Short registration marks along the margin of the instrument, not sample points.
  g.strokeStyle=rgba(tint,.32);g.lineWidth=1;g.beginPath();
  for(let x=tick,i=1;x<w-tick/2;x+=tick,i++)line(g,x+.5,0,x+.5,i%4?3:7);
  for(let y=tick,i=1;y<h-tick/2;y+=tick,i++)line(g,0,y+.5,i%4?3:7,y+.5);
  g.stroke();
}
function targeting(g,p,tint){
  const {x,y}=p, r=11;
  glow(g,x,y,25,tint,.30);
  circle(g,x,y,9,'rgba(12,21,27,.96)');g.lineWidth=1.3;g.strokeStyle=rgba(tint,.95);
  for(let n=0;n<3;n++)arc(g,x,y,r,-.25+n*TAU/3,1.25+n*TAU/3);
  g.strokeStyle=rgba(ice,.65);g.lineWidth=.8;g.beginPath();
  for(let n=0;n<4;n++){const a=Math.PI/4+n*Math.PI/2;line(g,x+Math.cos(a)*13,y+Math.sin(a)*13,x+Math.cos(a)*16.5,y+Math.sin(a)*16.5);}
  g.stroke();circle(g,x,y,2.9,rgba(ice,1));
}
// Distinct landmarks must be real, connected cells inside the sampled region.
// Prefer connected hubs, then spread the other landmarks over the visible chart.
function separated(points,w,h){
  const candidates=points.filter(p=>p.x>=22&&p.x<=w-22&&p.y>=22&&p.y<=h-22);
  const chosen=[];
  const minDist=clamp(Math.min(w,h)*.21,48,86),limit=w>=440?4:3;
  while(candidates.length&&chosen.length<limit){
    let best=-1,score=-Infinity;
    for(let i=0;i<candidates.length;i++){
      const p=candidates[i],d=chosen.length?Math.min(...chosen.map(q=>Math.hypot(p.x-q.x,p.y-q.y))):Infinity;
      if(d<minDist)continue;
      const mid=Math.hypot((p.x/w-.5)*1.25,p.y/h-.5);
      const s=chosen.length?Math.min(d,Math.min(w,h)*.68)-p.rank*1.4:-p.rank*2.2-mid*28;
      if(s>score){score=s;best=i;}
    }
    if(best<0)break;chosen.push(candidates.splice(best,1)[0]);
  }
  return chosen;
}
function regionLayout(scene,indices,w,h){
  const {cy,sy,cp,sp}=scene.view;
  const projected=indices.map(id=>{
    const [x,y,z]=scene.positions[id],d=-x*sy+z*cy,front=y*sp+d*cp,mag=1/(1-.14*front);
    return {id,x:(x*cy+z*sy)*mag,y:-(y*cp-d*sp)*mag,front};
  });
  const sorted=d=>projected.map(p=>p[d]).sort((a,b)=>a-b);
  const X=sorted('x'),Y=sorted('y'),Z=sorted('front'),q=(a,n)=>a[Math.floor((a.length-1)*n)]??0;
  // A few remote soma coordinates should not shrink the entire region to a speck.
  const x0=q(X,.009),x1=q(X,.991),y0=q(Y,.009),y1=q(Y,.991);
  const k=Math.min((w-38)/Math.max(.045,x1-x0),(h-34)/Math.max(.045,y1-y0));
  const z0=q(Z,.02),zd=Math.max(.05,q(Z,.98)-z0),lookup=new Map();
  for(const p of projected){
    p.x=w*.5+(p.x-(x0+x1)/2)*k;p.y=h*.5+(p.y-(y0+y1)/2)*k;
    p.z=clamp((p.front-z0)/zd,0,1);p.homeX=p.x;p.homeY=p.y;lookup.set(p.id,p);
  }
  const valid=scene.choices.flatMap((id,rank)=>lookup.has(id)?[{...lookup.get(id),rank}]:[]);
  const picks=separated(valid,w,h).map(p=>lookup.get(p.id));
  // Keep the robust opening composition, but pan across the full data, including its outliers.
  const extent=(a,mid,span)=>[(a[0]??mid)-mid,(a.at(-1)??mid)-mid].map(n=>n*k/span);
  return {projected,lookup,picks,selectable:[],segments:[],
    extent:[...extent(X,(x0+x1)/2,w),...extent(Y,(y0+y1)/2,h)]};
}
// Project once per size; zoom/pan only update screen coordinates. The drawing,
// visible markers and both hit tests read these same points (CSS pixels).
function frameRegion(layout,connected,connections,w,h,cam){
  const cx=w*(.5+cam.x),cy=h*(.5+cam.y),{lookup,selectable,segments}=layout;
  selectable.length=segments.length=0;
  for(const p of layout.projected){
    p.x=cx+(p.homeX-w/2)*cam.zoom;p.y=cy+(p.homeY-h/2)*cam.zoom;
    if(connected.has(p.id)&&p.x>=0&&p.x<=w&&p.y>=0&&p.y<=h)selectable.push(p);
  }
  for(const edge of connections){
    const u=lookup.get(edge.a),v=lookup.get(edge.b);
    if(Math.max(u.x,v.x)<0||Math.min(u.x,v.x)>w||Math.max(u.y,v.y)<0||Math.min(u.y,v.y)>h)continue;
    segments.push(edge);
  }
}
function hitRegion(layout,x,y,touch){
  let node=null,dist=(touch?16:9)**2;
  for(const p of layout.selectable){const d=(p.x-x)**2+(p.y-y)**2;if(d<dist){dist=d;node=p;}}
  // A dot wins at its centre; elsewhere the nearest line can win between dots.
  if(node&&dist<(touch?9:5)**2)return {node:node.id};
  let edge=null,best=Math.min((touch?8:4.5)**2,dist*.65);
  for(const e of layout.segments){
    const u=layout.lookup.get(e.a),v=layout.lookup.get(e.b),dx=v.x-u.x,dy=v.y-u.y,len=dx*dx+dy*dy;
    if(len<1)continue;
    const t=clamp(((x-u.x)*dx+(y-u.y)*dy)/len,0,1),d=(x-u.x-t*dx)**2+(y-u.y-t*dy)**2;
    if(d<best){best=d;edge=e;}
  }
  return edge?{edge}:node?{node:node.id}:null;
}
function drawRegion(g,layout,w,h,tint,model){
  const {projected,lookup,picks,selectable,segments}=layout;
  g.strokeStyle=rgba(mix(tint,ice,.10),.20);g.lineWidth=.75;g.beginPath();
  for(const {a,b} of segments){const u=lookup.get(a),v=lookup.get(b);line(g,u.x,u.y,v.x,v.y);}g.stroke();
  // Every density mark is centered on a real projected cell. Depth controls
  // pigment and diameter; nothing flickers or travels along these connections.
  const near=mix(tint,ice,.56),far=mix(tint,shadow,.48);
  const stamp=document.createElement('canvas');stamp.width=stamp.height=36;
  glow(stamp.getContext('2d'),18,18,18,tint,.15);
  const batches=Array.from({length:12},()=>[]);
  for(const p of projected){
    if(p.x < -14||p.y < -14||p.x>w+14||p.y>h+14)continue;
    const b=clamp(Math.floor(p.z*12),0,11);batches[b].push(p);
    if(p.id%9===0){const r=clamp(Math.min(w,h)*.056,7,22);g.drawImage(stamp,p.x-r,p.y-r,r*2,r*2);}
  }
  for(let b=0;b<12;b++){
    const z=b/11,r=(.56+z*.73)*clamp(h/290,.78,1.36);
    g.fillStyle=rgba(mix(far,near,z),.24+.37*z);g.beginPath();
    for(const p of batches[b]){g.moveTo(p.x+r,p.y);g.arc(p.x,p.y,r,0,TAU);}g.fill();
  }
  // Only the fainter location marks have no individual action.
  g.fillStyle=rgba(mix(tint,ice,.72),.96);g.beginPath();
  for(const p of selectable){const r=1.65+p.z*.75;g.moveTo(p.x+r,p.y);g.arc(p.x,p.y,r,0,TAU);}g.fill();
  for(const p of picks){
    if(!visiblePin(p,w,h))continue;
    if(!portrait(g,p,model(p.id),tint,38))targeting(g,p,tint);
  }
}
const visiblePin=(p,w,h)=>p.x>=20&&p.x<=w-20&&p.y>=20&&p.y<=h-20;
// A portrait can be magnified independently of a region or a partner list.
// Ring brackets mark it as an inset instead of suggesting a neurite in situ.
function portrait(g,p,model,tint,size){
  if(!model)return false;
  const {x,y}=p,r=size/2;
  g.lineWidth=1;circle(g,x,y,r+1,'#10191f');g.strokeStyle=rgba(tint,.51);arc(g,x,y,r,0,TAU);
  g.save();g.beginPath();g.arc(x,y,r-.6,0,TAU);g.clip();
  drawNeuron(g,model,{x:x-r*.81,y:y-r*.79,w:r*1.62,h:r*1.58},restingPose(),mix(tint,ice,.24),true);g.restore();
  g.strokeStyle=rgba(ice,.85);for(let i=0;i<2;i++)arc(g,x,y,r+.75,i*Math.PI+.35,i*Math.PI+.88);
  return true;
}
// Links are navigation, not axon trajectories. Give the morphology its own
// uninterrupted viewport and put the actual partners on a separate rail.
function cellLayout(ids,w,h,page){
  const vertical=w>=485&&h>=195&&w>=h*1.2;
  const side=vertical?clamp(w*.19,124,156):0;
  const band=vertical?0:clamp(h*.23,66,74),start=vertical?32:40,available=vertical?h-start-5:w-start-6;
  const slots=Math.max(2,Math.floor(available/(vertical?52:54))),pages=ids.length>slots?Math.ceil(ids.length/(slots-1)):1;
  const cap=pages>1?slots-1:slots,indices=ids.slice((page%pages)*cap,(page%pages+1)*cap);
  const n=indices.length+(pages>1?1:0),step=Math.min(vertical?60:64,available/Math.max(1,n));
  const loc=j=>vertical?{x:w-side/2,y:start+step*(j+.5)}:{x:start+step*(j+.5),y:h-band/2};
  return {vertical,main:{x:0,y:0,w:w-side,h:h-band},width:w,height:h,side,band,pages,step,
    points:indices.map((id,j)=>({id,...loc(j)})),pager:pages>1?loc(n-1):null};
}
const direction=flags=>flags===3?'双向':flags===1?'传出':'传入';
function drawRail(g,layout,tint){
  const {vertical:v,main,width:w,height:h}=layout;
  const alloy=v?g.createLinearGradient(main.w,0,w,0):g.createLinearGradient(0,main.h,0,h);
  alloy.addColorStop(0,'#1a304b');alloy.addColorStop(.08,'#14253c');alloy.addColorStop(1,'#0e1c30');
  g.fillStyle=alloy;if(v)g.fillRect(main.w,0,w-main.w,h);else g.fillRect(0,main.h,w,h-main.h);
  g.beginPath();g.strokeStyle=rgba(tint,.30);g.lineWidth=.85;
  if(v)line(g,main.w,0,main.w,h);else line(g,0,main.h,w,main.h);g.stroke();
  g.fillStyle=rgba(ice,.92);g.font='600 13px system-ui,sans-serif';g.textBaseline='middle';g.textAlign=v?'left':'center';
  g.fillText(t(v?'相连神经元':'相连'),v?main.w+12:21,v?16:main.h+layout.band/2);
}
function shapeBox(main){
  const px=clamp(main.w*.032,8,26),py=clamp(main.h*.035,6,21),top=main.h>132?22:8;
  return {x:main.x+px,y:main.y+py+top,w:Math.max(3,main.w-px*2),h:Math.max(3,main.h-2*py-top)};
}
let inspectorId=0;
function makeElement(tag,cls,text){
  const el=document.createElement(tag);el.className=cls;if(text!=null)el.textContent=text;return el;
}
function placeLabel(el,at,host){
  const gap=8,w=host.clientWidth,h=host.clientHeight,cw=el.offsetWidth,ch=el.offsetHeight;
  const x=at.x+15+cw<=w-gap?at.x+15:at.x-cw-13,y=at.y+16+ch<=h-gap?at.y+16:at.y-ch-12;
  el.style.left=clamp(x,gap,Math.max(gap,w-cw-gap))+'px';el.style.top=clamp(y,gap,Math.max(gap,h-ch-gap))+'px';
}
function createInspector(host,scene,onPick,redraw){
  const tip=makeElement('div','lens-tooltip'),title=makeElement('strong',''),detail=makeElement('span','');
  tip.id='lens-tooltip-'+ ++inspectorId;tip.setAttribute('role','tooltip');tip.hidden=true;tip.append(title,detail);host.append(tip);
  const card=makeElement('div','lens-link-card');card.hidden=card.inert=true;card.setAttribute('role','region');card.setAttribute('aria-label','连接两端');host.append(card);
  const id=i=>String(scene.rows[i][0]),type=i=>scene.morph?.(i)?.type,name=i=>type(i)||'神经元 '+id(i);
  let over=null,pinned=null,owner=null;
  function detach(){if(owner)owner.removeAttribute('aria-describedby');owner=null;}
  function hide(){
    if(tip.hidden)return;tip.hidden=true;over=null;detach();host.removeAttribute('data-point');redraw();
  }
  function unpin(focus=false){
    if(!pinned)return;pinned=null;if(focus)host.focus({preventScroll:true});
    card.hidden=card.inert=true;redraw();
  }
  function show(hit,at,button=null){
    if(!hit||pinned){hide();return;}
    const same=over&&(hit.edge?over.edge===hit.edge:over.node===hit.node&&hit.relation===over.relation);
    if(!same||owner!==button){
      detach();over=hit;
      if(hit.edge){
        const {a,b,both}=hit.edge,arrow=both?' ↔ ':' → ';title.textContent=name(a)+arrow+name(b);
        detail.textContent=(name(a)===name(b)?id(a)+arrow+id(b):both?'双向连接':'单向连接')+' · 点击看两端';tip.dataset.kind='edge';
      }else{
        title.textContent=type(hit.node)||'神经元';detail.textContent='编号 '+id(hit.node)+(hit.relation?' · '+hit.relation:'');
        tip.dataset.kind=hit.relation?'partner':'node';
      }
      owner=button;if(owner)owner.setAttribute('aria-describedby',tip.id);redraw();
    }
    tip.hidden=false;placeLabel(tip,at,host);
    if(scene.kind==='region')host.toggleAttribute('data-point',!button);
  }
  function pin(edge,at){
    hide();pinned={edge};card.replaceChildren();
    const head=makeElement('div','link-heading'),close=makeElement('button','link-close','×');close.type='button';close.setAttribute('aria-label','关闭连接');
    close.addEventListener('click',()=>unpin(true));head.append(makeElement('strong','',edge.both?'双向连接':'单向连接'),close);
    const ends=makeElement('div','link-ends');
    for(const [i,label] of [[edge.a,edge.both?'一端':'传出端'],[edge.b,edge.both?'另一端':'接收端']]){
      if(ends.children.length)ends.append(makeElement('span','link-arrow',edge.both?'↔':'→'));
      const b=makeElement('button','link-end');b.type='button';b.dataset.endpoint=String(i);
      b.append(makeElement('small','',label),makeElement('strong','',type(i)||'神经元'),makeElement('span','','编号 '+id(i)));
      b.addEventListener('click',e=>{const r=b.getBoundingClientRect();unpin();onPick(i,e.detail?{x:e.clientX,y:e.clientY}:{x:r.left+r.width/2,y:r.top+r.height/2});});ends.append(b);
    }
    card.append(head,ends);card.hidden=card.inert=false;placeLabel(card,at,host);ends.querySelector('button').focus({preventScroll:true});redraw();
  }
  return {show,hide,pin,get active(){return pinned||over;},get pinned(){return !!pinned;},
    // Hover and keyboard-focus tips are not a layer in the navigation stack.
    dismiss(focus=false){const hadCard=!!pinned;hide();unpin(focus);return hadCard;},destroy(){detach();card.remove();tip.remove();}};
}
function zoomBar(host,change,reset){
  const bar=makeElement('div','lens-zoom');bar.setAttribute('role','group');bar.setAttribute('aria-label','图像缩放');
  const btn=(name,text,fn)=>{const b=makeElement('button','',text);b.type='button';b.title=name;b.setAttribute('aria-label',name);b.addEventListener('click',fn);bar.append(b);return b;};
  const minus=btn('缩小','−',()=>change(1/1.4)),value=btn('恢复原大小','100%',reset),plus=btn('放大','+',()=>change(1.4));
  host.append(bar);
  return {update(z,band,available){bar.hidden=!available;bar.style.bottom=(band+7)+'px';value.textContent=Math.round(z*100)+'%';minus.disabled=z<=.65;plus.disabled=z>=6;},destroy(){bar.remove();}};
}
/** All navigation indexes refer to the original atlas, never to model vertices. */
export function mountLensMap(host,scene,onPick){
  const canvas=document.createElement('canvas');canvas.className='lens-map-canvas';canvas.setAttribute('aria-hidden','true');
  host.append(canvas);const layer=document.createElement('canvas');
  const ctx=canvas.getContext('2d'),staticCtx=layer.getContext('2d'),region=scene.kind==='region',tint=color(scene.accent);
  const ids=[...new Set(scene.members)],set=new Set(ids),connected=new Set(),neighbors=new Map(),choices=[...new Set(scene.choices)],pairs=new Map();
  for(const e of scene.edges){
    const [s,t]=e;connected.add(s);connected.add(t);
    if(region&&s!==t&&set.has(s)&&set.has(t)){
      const key=Math.min(s,t)+':'+Math.max(s,t),opposite=pairs.get(key);
      if(!opposite)pairs.set(key,{a:s,b:t,both:false});else if(opposite.a===t)opposite.both=true;
    }
    if(s===scene.current&&t!==s)neighbors.set(t,(neighbors.get(t)||0)|1);
    if(t===scene.current&&s!==t)neighbors.set(s,(neighbors.get(s)||0)|2);
  }
  const connections=[...pairs.values()],model=id=>neuronGeometry(scene.morph?.(id));
  const cam=scene.camera??{zoom:1,x:0,y:0},pose=(cam.pose??=restingPose()),pointers=new Map();
  const reduced=matchMedia('(prefers-reduced-motion: reduce)');
  let travel=null;
  let targets=[],layout=null,page=0,width=0,height=0,dpr=0,dead=false,dragged=false,raf=0,current=null,dirty=false,gesture=false;
  let arbor=null,arborTried=false;
  host.dataset.kind=scene.kind;
  host.setAttribute('role','region');host.tabIndex=0;
  host.setAttribute('aria-label',region?'神经区域图。拖动平移，滚轮或加减键缩放；Shift 加方向键平移，左右键选择神经连接，回车查看两端，Home 复位。':'神经元形态和相连神经元');
  const inspector=createInspector(host,scene,onPick,queue),zoom=zoomBar(host,stepZoom,resetView);
  function button(p,label,click){
    const b=document.createElement('button');b.type='button';b.className='lens-star';b.setAttribute('aria-label',label);
    if(p.id!=null)b.dataset.node=String(p.id);else b.dataset.mapPage='';
    b.style.left=p.x+'px';b.style.top=p.y+'px';
    if(!region){
      // The portrait and its labels live inside one native button. Nothing is
      // painted under an unrelated, differently sized hover or focus outline.
      const row=layout.vertical;b.classList.add('lens-partner');b.dataset.axis=row?'row':'tile';
      b.style.width=(row?layout.side-12:Math.max(44,layout.step-3))+'px';
      b.style.height=(row?Math.max(44,layout.step-5):layout.band-4)+'px';
      const icon=document.createElement('span'),name=document.createElement('span'),dir=document.createElement('span');
      icon.className='partner-portrait';name.className='partner-name';dir.className='partner-direction';
      if(p.id!=null){
        const thumb=document.createElement('canvas');thumb.width=thumb.height=Math.round(32*dpr);thumb.setAttribute('aria-hidden','true');
        const g=thumb.getContext('2d'),tree=model(p.id);
        if(g){g.setTransform(thumb.width/32,0,0,thumb.height/32,0,0);
          if(tree)drawNeuron(g,tree,{x:2,y:2,w:28,h:28},restingPose(),mix(tint,ice,.32),true);
          else targeting(g,{x:16,y:16},tint);}
        icon.append(thumb);name.textContent=scene.morph?.(p.id)?.type||String(scene.rows[p.id][0]);
        dir.textContent=direction(neighbors.get(p.id));
        if(scene.visited.has(p.id)){b.dataset.seen='';b.setAttribute('aria-label',label+'，已看过');}
      }else{icon.textContent='···';name.textContent='换组';}
      b.append(icon,name);if(dir.textContent)b.append(dir);
    }
    if(p.id!=null){
      const target={node:p.id,relation:region?'':direction(neighbors.get(p.id))};
      const show=e=>{
        if(pointers.size||e.pointerType==='touch'||(e.type==='focus'&&!b.matches(':focus-visible')))return;
        inspector.show(target,e.type==='focus'?localCenter(b):localPoint(e),b);
      };
      b.addEventListener('pointerenter',show);b.addEventListener('focus',show);b.addEventListener('blur',()=>inspector.hide());
    }
    b.addEventListener('click',e=>{
      e.stopPropagation();if(e.detail&&dragged)return;
      inspector.dismiss();const r=b.getBoundingClientRect(),o=e.detail?{x:e.clientX,y:e.clientY}:{x:r.x+r.width/2,y:r.y+r.height/2};click(o);
    });host.append(b);targets.push(b);
  }
  function refreshFrame(){
    if(!dirty||!layout)return;dirty=false;
    if(region){
      frameRegion(layout,connected,connections,width,height,cam);
      const g=staticCtx;if(g){g.setTransform(dpr,0,0,dpr,0,0);plate(g,width,height,tint);drawRegion(g,layout,width,height,tint,model);}
      for(const b of targets){
        const p=layout.lookup.get(Number(b.dataset.node));if(!p)continue;
        b.hidden=!visiblePin(p,width,height);b.style.left=p.x+'px';b.style.top=p.y+'px';
      }
    }
    host.dataset.zoom=String(cam.zoom);host.toggleAttribute('data-zoomed',cam.zoom>1);zoom.update(cam.zoom,region?0:layout.band,region||!!current);
  }
  function paint(){
    if(dead||!ctx||!layout)return;refreshFrame();
    ctx.setTransform(1,0,0,1,0,0);
    if(arbor)ctx.clearRect(0,0,canvas.width,canvas.height);else ctx.drawImage(layer,0,0);
    ctx.setTransform(dpr,0,0,dpr,0,0);
    if(!region&&current){
      const m=layout.main,b=shapeBox(m),z=cam.zoom;
      const box={x:m.w*(.5+cam.x)+(b.x-m.w/2)*z,y:m.h*(.5+cam.y)+(b.y-m.h/2)*z,w:b.w*z,h:b.h*z};
      ctx.save();ctx.beginPath();ctx.rect(0,0,m.w,m.h);ctx.clip();
      if(!arbor?.draw(ctx,box,pose,tint,m,dpr))drawNeuron(ctx,current,box,pose,tint);
      ctx.restore();
    }
    const hit=inspector.active;
    if(region&&hit){
      ctx.lineWidth=1.7;ctx.strokeStyle=rgba(mix(tint,ice,.44),.98);
      if(hit.edge){
        const u=layout.lookup.get(hit.edge.a),v=layout.lookup.get(hit.edge.b);
        ctx.beginPath();line(ctx,u.x,u.y,v.x,v.y);ctx.stroke();for(const p of [u,v])arc(ctx,p.x,p.y,4,0,TAU);
      }else{const p=layout.lookup.get(hit.node);if(p)arc(ctx,p.x,p.y,7,0,TAU);}
    }
  }
  function queue(){if(!raf&&!dead)raf=requestAnimationFrame(now=>{raf=0;advanceView(now);paint();if(travel)queue();});}
  function render(force=false){
    if(dead)return;
    const w=host.clientWidth,h=host.clientHeight,ratio=Math.min(2,window.devicePixelRatio||1);
    if(w<1||h<1||(!force&&w===width&&h===height&&ratio===dpr))return;
    const focus=host.contains(document.activeElement)?document.activeElement.dataset.node:null;
    inspector.dismiss();width=w;height=h;dpr=ratio;
    const px=Math.round(w*ratio),py=Math.round(h*ratio);
    for(const c of [canvas,layer]){if(c.width!==px)c.width=px;if(c.height!==py)c.height=py;}
    for(const b of targets)b.remove();targets=[];
    const g=staticCtx;
    if(g&&!region){g.setTransform(ratio,0,0,ratio,0,0);plate(g,w,h,tint);}
    if(region){
      layout=regionLayout(scene,ids,w,h);
      host.dataset.portraits=String(layout.picks.filter(p=>model(p.id)).length);
    }else{
      layout=cellLayout(choices.filter(id=>id!==scene.current&&neighbors.has(id)),w,h,page);
      current=model(scene.current);
      const sourceState=scene.morphState?.();
      const state=current?'reconstruction':sourceState==='error'?'error':sourceState==='loading'?'loading':'unavailable';
      if(state==='error' && host.dataset.morphology!=='error')
        message.error('神经元形态未能加载，请稍后再试。', {key:'morphology'});
      host.dataset.morphology=state;
      if(current){
        // Static plate, depth-tested specimen, then the transparent label/interaction canvas.
        if(!arborTried){
          arborTried=true;arbor=createArborSurface(current,queue);layer.className='lens-plate';layer.setAttribute('aria-hidden','true');
          if(arbor)canvas.before(layer,arbor.canvas);
        }
        host.tabIndex=0;host.setAttribute('aria-label','神经元三维形态，拖动或方向键旋转，Shift 加拖动或方向键平移，滚轮或加减键缩放，Home 复位');
      }else host.removeAttribute('tabindex');
      if(g){
        drawRail(g,layout,tint);
        const m=layout.main;
        g.textBaseline='middle';
        if(!current && state!=='error'){
          g.textAlign='center';g.font='500 14px system-ui,sans-serif';g.fillStyle=rgba(ice,.91);
          g.fillText(t(state==='loading'?'正在展开形态…':'尚无这颗神经元的形态'),m.w*.5,m.h*.50);
        }
      }
    }
    for(const p of region?layout.picks:layout.points){
      const type=scene.morph?.(p.id)?.type,relation=region?'':'，'+direction(neighbors.get(p.id));
      button(p,'探索神经元 '+scene.rows[p.id][0]+(type?'，'+type+' 型':'')+relation,o=>onPick(p.id,o));
    }
    if(layout.pager)button(layout.pager,'换一组相连神经元',()=>{page=(page+1)%layout.pages;render(true);host.querySelector('[data-map-page]')?.focus({preventScroll:true});});
    bound();dirty=true;refreshFrame();
    if(focus!=null)targets.find(b=>b.dataset.node===focus&&!b.hidden)?.focus({preventScroll:true});
    paint();
  }
  function localPoint(e){
    const r=host.getBoundingClientRect();return {x:(e.clientX-r.left)*width/r.width,y:(e.clientY-r.top)*height/r.height};
  }
  function localCenter(b){
    const r=b.getBoundingClientRect();return localPoint({clientX:r.left+r.width/2,clientY:r.top+r.height/2});
  }
  const area=()=>region?{w:width,h:height}:layout.main;
  const inPlot=p=>layout&&p.x>=0&&p.y>=0&&p.x<=area().w&&p.y<=area().h&&(region||!!current);
  const chrome=el=>el.closest('.lens-zoom,.lens-link-card');
  function bound(){
    if(!layout)return;
    let ext=layout.extent;
    if(!region){
      const m=area(),b=shapeBox(m),r=Math.min(b.w,b.h)*.47;
      const x=b.x+b.w/2-m.w/2,y=b.y+b.h/2-m.h/2;
      ext=[(x-r)/m.w,(x+r)/m.w,(y-r)/m.h,(y+r)/m.h];
    }
    // Bring either extreme to the middle of the plot, with a little room beyond
    // it for a finger/tooltip. Offsets are fractions of the viewport, not of zoom.
    const limit=(v,lo,hi)=>clamp(v,Math.min(0,-hi*cam.zoom)-.12,Math.max(0,-lo*cam.zoom)+.12);
    cam.x=limit(cam.x,ext[0],ext[1]);cam.y=limit(cam.y,ext[2],ext[3]);
  }
  function invalidate(){inspector.dismiss();dirty=true;queue();}
  // Ease discrete +/- and reset only. The canvas, picking geometry and zoom
  // readout are painted from the same camera on each frame; gestures stay 1:1.
  const viewNow=()=>({zoom:cam.zoom,x:cam.x,y:cam.y,yaw:pose.yaw,pitch:pose.pitch});
  function applyView(v){cam.zoom=v.zoom;cam.x=v.x;cam.y=v.y;pose.yaw=v.yaw;pose.pitch=v.pitch;bound();dirty=true;}
  function finishView(){if(travel){const {to}=travel;travel=null;applyView(to);queue();}}
  function motionSetting(){if(reduced.matches||document.hidden)finishView();}
  function moveView(to){
    const from=viewNow(),angle=to.yaw-from.yaw;
    inspector.dismiss();travel={from,to,start:performance.now(),yaw:Math.atan2(Math.sin(angle),Math.cos(angle))};
    if(reduced.matches||document.hidden)finishView();else queue();
  }
  function advanceView(now){
    if(!travel)return;
    if(host.closest('[inert]')){travel=null;return;}
    const {from,to,start,yaw}=travel,t=clamp((now-start)/185,0,1);
    if(t===1){travel=null;applyView(to);return;}
    const k=1-(1-t)**3,mix=(a,b)=>a+(b-a)*k;
    applyView({zoom:mix(from.zoom,to.zoom),x:mix(from.x,to.x),y:mix(from.y,to.y),yaw:from.yaw+yaw*k,pitch:mix(from.pitch,to.pitch)});
  }
  function stepZoom(f){
    if(!layout||(!region&&!current))return;
    const v=travel?.to??viewNow(),z=clamp(v.zoom*f,.65,6);
    if(z!==v.zoom)moveView({...v,zoom:z,x:v.x*z/v.zoom,y:v.y*z/v.zoom});
  }
  function resetView(){moveView({zoom:1,x:0,y:0,...restingPose()});}
  function magnify(f,anchor,pan={x:0,y:0}){
    if(!layout||(!region&&!current))return;
    travel=null;
    const m=area(),z=clamp(cam.zoom*f,.65,6),ratio=z/cam.zoom;
    const ax=(anchor?anchor.x/m.w:.5)-.5,ay=(anchor?anchor.y/m.h:.5)-.5;
    cam.x=ax+(cam.x-ax)*ratio+pan.x/m.w;cam.y=ay+(cam.y-ay)*ratio+pan.y/m.h;cam.zoom=z;
    bound();invalidate();
  }
  function wheel(e){
    const at=localPoint(e);if(chrome(e.target)||!inPlot(at))return;
    e.preventDefault();if(safariScale)return;
    const d=e.deltaY*(e.deltaMode===1?16:e.deltaMode===2?area().h:1);
    magnify(Math.exp(-clamp(d,-550,550)*(e.ctrlKey ? .009 : .0022)),at);
  }
  let safariScale=0;
  function safari(e){
    if(!layout||chrome(e.target)||!Number.isFinite(e.scale))return;
    if(e.type==='gestureend'){if(safariScale)e.preventDefault();safariScale=0;return;}
    const p=localPoint(e),at=Number.isFinite(p.x)&&Number.isFinite(p.y)?p:null;
    if(at&&!inPlot(at))return;e.preventDefault();
    if(pointers.size>1)return; // touchscreen pinch is handled by Pointer Events
    if(e.type==='gesturestart'){safariScale=e.scale||1;inspector.dismiss();}
    else if(safariScale&&e.scale>0){magnify(e.scale/safariScale,at);safariScale=e.scale;}
  }
  function down(e){
    if(!layout||e.button!==0||chrome(e.target))return;
    travel=null;
    if(!pointers.size){dragged=false;gesture=false;}
    const pt=localPoint(e);if(!inPlot(pt)||pointers.size>=2||(!region&&e.target.closest('button')))return;
    inspector.dismiss();pointers.set(e.pointerId,{...pt,ox:pt.x,oy:pt.y,pan:region||e.shiftKey});
    if(!e.target.closest('button')){host.focus({preventScroll:true});host.setPointerCapture(e.pointerId);}
    if(pointers.size===2){dragged=gesture=true;host.dataset.dragging='';}
  }
  function move(e){
    const pt=localPoint(e),p=pointers.get(e.pointerId);
    if(!p){
      if(!layout||e.pointerType==='touch'||pointers.size||inspector.pinned)return;
      const b=e.target.closest('.lens-star[data-node]');
      if(b){const i=Number(b.dataset.node);inspector.show({node:i,relation:region?'':direction(neighbors.get(i))},pt,b);}
      else if(region&&!chrome(e.target)){refreshFrame();inspector.show(hitRegion(layout,pt.x,pt.y,false),pt);}
      else inspector.hide();
      return;
    }
    if(pointers.size===2){
      const q=[...pointers.values()].find(x=>x!==p),d=Math.hypot(p.x-q.x,p.y-q.y),nd=Math.hypot(pt.x-q.x,pt.y-q.y);
      if(d>2&&nd>2)magnify(nd/d,{x:(p.x+q.x)/2,y:(p.y+q.y)/2},{x:(pt.x-p.x)/2,y:(pt.y-p.y)/2});
    }else if(!gesture){
      if(!dragged&&Math.hypot(pt.x-p.ox,pt.y-p.oy)<5)return;
      dragged=true;host.dataset.dragging='';if(!host.hasPointerCapture(e.pointerId))host.setPointerCapture(e.pointerId);
      if(p.pan){const m=area();cam.x+=(pt.x-p.x)/m.w;cam.y+=(pt.y-p.y)/m.h;bound();invalidate();}
      else{pose.yaw+=(pt.x-p.x)*.009;pose.pitch=clamp(pose.pitch+(p.y-pt.y)*.009,-1.5,1.5);queue();}
    }
    p.x=pt.x;p.y=pt.y;
  }
  function up(e){
    if(!pointers.has(e.pointerId))return;
    pointers.delete(e.pointerId);if(e.type==='pointercancel')dragged=true;
    if(host.hasPointerCapture(e.pointerId))host.releasePointerCapture(e.pointerId);
    if(!pointers.size){delete host.dataset.dragging;if(dragged)queue();}
  }
  let edgeCursor=-1;
  function key(e){
    if(e.key==='Escape'&&inspector.dismiss(true)){e.preventDefault();e.stopPropagation();return;}
    if(e.target!==host||!layout)return;
    if(!['+','=','-','Home','0'].includes(e.key))travel=null;
    const active=inspector.active;
    if(['+','=','-','Home','0'].includes(e.key)){
      if(e.key==='Home'||e.key==='0')resetView();else stepZoom(e.key==='-'?1/1.4:1.4);
    }else if(e.shiftKey&&['ArrowRight','ArrowLeft','ArrowDown','ArrowUp'].includes(e.key)&&(region||current)){
      if(e.key==='ArrowRight')cam.x+=.12;if(e.key==='ArrowLeft')cam.x-=.12;
      if(e.key==='ArrowDown')cam.y+=.12;if(e.key==='ArrowUp')cam.y-=.12;
      bound();invalidate();
    }else if(region&&['ArrowRight','ArrowLeft'].includes(e.key)){
      refreshFrame();const list=layout.segments;if(!list.length)return;
      edgeCursor=(edgeCursor+(e.key==='ArrowRight'?1:-1)+list.length)%list.length;
      const edge=list[edgeCursor],u=layout.lookup.get(edge.a),v=layout.lookup.get(edge.b);
      inspector.show({edge},{x:clamp((u.x+v.x)/2,0,width),y:clamp((u.y+v.y)/2,0,height)},host);
    }else if(region&&e.key==='Enter'&&active?.edge){
      const {a,b}=active.edge,u=layout.lookup.get(a),v=layout.lookup.get(b);
      inspector.pin(active.edge,{x:clamp((u.x+v.x)/2,0,width),y:clamp((u.y+v.y)/2,0,height)});
    }else if(!region&&current){
      switch(e.key){
        case 'ArrowRight':pose.yaw+=.14;break;case 'ArrowLeft':pose.yaw-=.14;break;
        case 'ArrowDown':pose.pitch=clamp(pose.pitch-.14,-1.5,1.5);break;case 'ArrowUp':pose.pitch=clamp(pose.pitch+.14,-1.5,1.5);break;
        default:return;
      }queue();
    }else return;
    e.preventDefault();
  }
  function plotClick(e){
    if(!region||!layout||dragged||e.target.closest('button')||chrome(e.target))return;
    refreshFrame();const pt=localPoint(e),hit=hitRegion(layout,pt.x,pt.y,e.pointerType==='touch');
    if(hit?.edge)inspector.pin(hit.edge,pt);
    else if(hit){inspector.dismiss();onPick(hit.node,{x:e.clientX,y:e.clientY});}else inspector.dismiss();
  }
  function pickFromDirectory(hit){
    if(dead||!layout)return;travel=null;refreshFrame();
    const u=layout.lookup.get(hit.edge?hit.edge.a:hit.node),v=hit.edge?layout.lookup.get(hit.edge.b):u;
    if(!u||!v)return;
    const pad=Math.min(44,width/8,height/8);
    const inside=p=>p.x>=pad&&p.x<=width-pad&&p.y>=pad&&p.y<=height-pad;
    if(!inside(u)||!inside(v)){
      if(hit.edge)cam.zoom=clamp(Math.min(cam.zoom,(width-2*pad)/Math.max(1,Math.abs(u.homeX-v.homeX)),
        (height-2*pad)/Math.max(1,Math.abs(u.homeY-v.homeY))),.65,6);
      cam.x=(.5-(u.homeX+v.homeX)/(2*width))*cam.zoom;cam.y=(.5-(u.homeY+v.homeY)/(2*height))*cam.zoom;
      bound();dirty=true;paint();
    }
    const p={x:(u.x+v.x)/2,y:(u.y+v.y)/2};
    if(hit.edge){inspector.pin(hit.edge,p);return;}
    const r=host.getBoundingClientRect();onPick(hit.node,{x:r.left+p.x*r.width/width,y:r.top+p.y*r.height/height});
  }
  function directory(){
    // Use the map's selectable cell set and its actual directed pairs, even
    // outside the camera. Faint density marks are not navigable neurons.
    const selectable=ids.filter(i=>connected.has(i)).sort((a,b)=>scene.degree(b)-scene.degree(a)||scene.rows[a][0]-scene.rows[b][0]);
    const info=new Map(selectable.map(i=>{
      const id=String(scene.rows[i][0]),group=scene.groupName(i),name=scene.morph?.(i)?.type||group;
      return [i,{id,name,terms:(name+' '+group+' '+english(group)+' ID 编号 '+id).normalize('NFKC').toLowerCase()}];
    }));
    const nodes=selectable.map(i=>{const {id,name,terms}=info.get(i);return {hit:{node:i},title:name,
      detail:'编号 '+id+' · '+scene.degree(i)+' 个相连神经元',search:terms};});
    const edges=connections.map(edge=>{
      const a=info.get(edge.a),b=info.get(edge.b),arrow=edge.both?' ↔ ':' → ',dir=edge.both?'双向':'单向';
      return {hit:{edge},title:a.name+arrow+b.name,detail:dir+' · '+a.id+arrow+b.id,search:a.terms+' '+b.terms+' '+dir+' '+english(dir).toLowerCase()};
    });
    return {nodes,edges,pick:pickFromDirectory};
  }
  const handlers=[['pointerdown',down],['pointermove',move],['pointerleave',()=>inspector.hide()],['lostpointercapture',up],
    ['click',plotClick],['keydown',key],['wheel',wheel,{passive:false}],
    ...['gesturestart','gesturechange','gestureend'].map(k=>[k,safari,{passive:false}])];
  for(const h of handlers)host.addEventListener(...h);
  window.addEventListener('pointerup',up);window.addEventListener('pointercancel',up);
  reduced.addEventListener('change',motionSetting);document.addEventListener('visibilitychange',motionSetting);
  const obs=new ResizeObserver(()=>render());obs.observe(host);render();
  function publicView(){
    const edge=inspector.pinned && inspector.active.edge;
    return {pose:[cam.zoom,cam.x,cam.y,pose.yaw,pose.pitch],page,edge:edge?[edge.a,edge.b]:[]};
  }
  function applyPublicView(v){
    const [z,x,y,yaw,pitch]=v.pose;
    if(page!==v.page&&!region){page=v.page;render(true);}
    if(!layout)return;
    if(cam.zoom!==z||cam.x!==x||cam.y!==y||pose.yaw!==yaw||pose.pitch!==pitch){
      travel=null;applyView({zoom:z,x,y,yaw,pitch});queue();
    }
    const prev=inspector.pinned&&inspector.active.edge;
    if(!v.edge.length){if(prev)inspector.dismiss();return;}
    const [a,b]=v.edge;
    if(prev&&prev.a===a&&prev.b===b)return;
    const edge=pairs.get(Math.min(a,b)+':'+Math.max(a,b));
    if(edge)pickFromDirectory({edge});
  }
  return {publicView,applyPublicView,directory:region?directory:null,refresh:()=>render(true),dismiss:()=>inspector.dismiss(true),destroy(){
    dead=true;travel=null;obs.disconnect();cancelAnimationFrame(raf);pointers.clear();inspector.destroy();zoom.destroy();
    reduced.removeEventListener('change',motionSetting);document.removeEventListener('visibilitychange',motionSetting);
    for(const [type,fn] of handlers)host.removeEventListener(type,fn);
    window.removeEventListener('pointerup',up);window.removeEventListener('pointercancel',up);
    targets.forEach(b=>b.remove());arbor?.destroy();layer.remove();canvas.remove();targets=[];layout=null;
  }};
}
