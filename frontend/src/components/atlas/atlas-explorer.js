import {bindTouchKeyboard} from '../display/touch-keyboard.js';
/* Read-only atlas navigation. Every member and every step to a partner refers
 * to a row/index pair in the same atlas that is on the large display. */
import {mountLensMap} from "./lens-map.js";
import {getLocale} from '../../shared/locale.js';
import {guideFor} from "./atlas-guide.js";

const regions={
  left:{name:"左视叶",accent:"#85d5c4"},central:{name:"中央脑",accent:"#d2e5e7"},
  right:{name:"右视叶",accent:"#a5cfdf"},vnc:{name:"腹神经索",accent:"#87c0eb"},projection:{name:"视觉通路",accent:"#afcfc1"}
};
const cellNames=["中央脑神经元","视叶神经元","视觉通路神经元","感光细胞","感光细胞","视觉中继细胞","视觉中继细胞","腹神经索神经元"];
const norm=(x,lo=0,hi=1)=>Math.max(lo,Math.min(hi,x));
const local=(p,r)=>({x:norm((p.x-r.left)/r.width),y:norm((p.y-r.top)/r.height)});
const client=(p,r)=>({x:r.left+r.width*p.x,y:r.top+r.height*p.y});
const center=el=>client({x:.5,y:.5},el.getBoundingClientRect());
const format=n=>n.toLocaleString("zh-CN");
function element(tag,cls,text){
  const node=document.createElement(tag);node.className=cls;if(text!==undefined)node.textContent=text;return node;
}
function regionFor(p){
  if(p[3]===7)return "vnc";
  if(p[3]===0)return "central";
  if(p[3]===2)return "projection";
  if(p[3]===1)return p[0]<0?"left":"right"; // spatial side of this optic soma
  return p[3]===3||p[3]===5?"left":"right";
}

// One native dialog supplies focus trapping, Escape and a screen-reader label.
// Anchor it to the window being explained rather than covering the other screen.
function createHelp(scene,win,context,settle){
  const dialog=document.getElementById("brainGuide");
  const whole=scene.querySelector("#atlasHelp"),lens=win.querySelector("#lensHelp");
  const title=dialog.querySelector("#guideTitle"),text=dialog.querySelector("#guideText");
  const dismiss=dialog.querySelector("#guideClose");
  let trigger=null,body=null;
  function place(){
    if(!trigger)return;
    const b=trigger.getBoundingClientRect(),host=(trigger===whole?scene:win).getBoundingClientRect(),gap=8;
    const left=Math.max(gap,host.left+gap),right=Math.min(window.innerWidth-gap,host.right-gap);
    const top=Math.max(gap,host.top+gap),bottom=Math.min(window.innerHeight-gap,host.bottom-gap);
    const width=Math.min(380,Math.max(1,right-left)),y=Math.max(top,Math.min(b.bottom+gap,bottom-145));
    dialog.style.setProperty("--guide-width",width+"px");dialog.style.setProperty("--guide-left",norm(b.right-width,left,right-width)+"px");
    dialog.style.setProperty("--guide-top",y+"px");dialog.style.setProperty("--guide-height",Math.max(1,bottom-y)+"px");
  }
  function refresh(){
    if(!trigger)return;
    const c=context(trigger===whole),info=guideFor(c,getLocale());
    title.textContent=info.title;text.replaceChildren(...info.paragraphs.map(p=>element("p","",p)));
    dialog.style.setProperty("--lens-accent",c.accent);
    if(dialog.open)place();
  }
  function open(e){
    settle();trigger=e.currentTarget;body=trigger===whole?scene:win;observer.observe(body);
    refresh();place();trigger.setAttribute("aria-expanded","true");dialog.showModal();
  }
  function close(){if(dialog.open)dialog.close();}
  function closed(){
    if(dialog.open)return; // A queued close must not tear down a reopened guide.
    if(body)observer.unobserve(body);body=null;const b=trigger;trigger=null;
    b?.setAttribute("aria-expanded","false");if(b?.isConnected&&b.offsetWidth)b.focus({preventScroll:true});
  }
  function outside(e){
    if(e.target!==dialog)return;const r=dialog.getBoundingClientRect();
    if(e.clientX<r.left||e.clientX>r.right||e.clientY<r.top||e.clientY>r.bottom)close();
  }
  const observer=new ResizeObserver(place),events=new AbortController(),opts={signal:events.signal};
  for(const b of [whole,lens]){b.disabled=false;b.addEventListener("click",open,opts);}
  dismiss.addEventListener("click",close,opts);dialog.addEventListener("close",closed,opts);dialog.addEventListener("click",outside,opts);
  window.addEventListener("resize",place,opts);
  return {refresh,close,get shown(){return dialog.open;},setShown(on,inLens){if(on&&!dialog.open)open({currentTarget:inLens?lens:whole});else if(!on)close();},destroy(){close();observer.disconnect();events.abort();}};
}

// The kiosk can be browsed without typing. Search narrows the whole regional
// list, not just the current page; opening the drawer never focuses the keyboard.
function createRegionFinder(trigger,getSource){
  const dialog=document.getElementById("regionFinder");
  if(!trigger||!dialog)return {close(){},destroy(){}};
  const title=dialog.querySelector("#finderTitle");
  const input=dialog.querySelector("#finderQuery"),list=dialog.querySelector("#finderRows"),empty=dialog.querySelector("#finderEmpty");
  const keyboard=bindTouchKeyboard(input);
  const prev=dialog.querySelector("#finderPrev"),next=dialog.querySelector("#finderNext"),count=dialog.querySelector("#finderCount");
  const rail=dialog.querySelector(".finder-kinds"),kinds=[...rail.querySelectorAll("button")],pageSize=12;
  const normal=s=>s.normalize("NFKC").trim().toLowerCase();
  const events=new AbortController(),opts={signal:events.signal};
  let source=null,visible=[];
  function render(reveal=false){
    if(!source)return;
    const s=source.state,all=source[s.kind],words=normal(s.query).split(/\s+/).filter(Boolean);
    const matches=words.length?all.filter(row=>words.every(word=>row.search.includes(word))):all;
    const pages=Math.max(1,Math.ceil(matches.length/pageSize));s.page=Math.min(s.page,pages-1);
    const start=s.page*pageSize;visible=matches.slice(start,start+pageSize);
    for(const b of kinds)b.setAttribute("aria-pressed",String(b.dataset.kind===s.kind));
    const prompt=s.kind==="edges"?"搜任一端神经元的类型或编号":"搜神经元类型或编号";
    input.placeholder=prompt;input.setAttribute("aria-label",prompt);
    list.toggleAttribute("data-reveal",reveal);
    list.replaceChildren(...visible.map((row,idx)=>{
      const li=element("li",""),b=element("button","finder-row");b.type="button";b.dataset.choice=String(idx);
      b.append(element("strong","",row.title),element("small","",row.detail));li.append(b);return li;
    }));
    list.parentElement.scrollTop=0;empty.hidden=!!matches.length;
    empty.textContent=matches.length?"":words.length?"没找到，换个类型或编号试试。":"这个区域没有可选的"+(s.kind==="edges"?"神经连接。":"神经元。");
    count.textContent=matches.length?(start+1)+"–"+(start+visible.length)+" / "+format(matches.length):"0 个结果";
    prev.disabled=s.page===0;next.disabled=s.page+1>=pages;
  }
  function close(){if(dialog.open)dialog.close();}
  function open(){
    if(dialog.open)return;
    source=getSource();if(!source)return;
    title.textContent=source.name+"图鉴";dialog.style.setProperty("--lens-accent",source.accent);
    rail.removeAttribute("data-glide");input.value=source.state.query;render();trigger.focus({preventScroll:true});trigger.setAttribute("aria-expanded","true");
    dialog.showModal();title.focus({preventScroll:true});
  }
  trigger.addEventListener("click",open,opts);
  function chooseKind(b){
    if(!source||source.state.kind===b.dataset.kind)return;
    rail.setAttribute("data-glide","");source.state.kind=b.dataset.kind;source.state.page=0;render(true);
  }
  for(const b of kinds)b.addEventListener("click",()=>chooseKind(b),opts);
  rail.addEventListener("keydown",e=>{
    const i=kinds.indexOf(e.target),n=kinds.length;
    if(i<0||e.altKey||e.ctrlKey||e.metaKey||e.shiftKey)return;
    const j={ArrowRight:(i+1)%n,ArrowLeft:(i+n-1)%n,Home:0,End:n-1}[e.key];
    if(j===undefined)return;e.preventDefault();kinds[j].focus({preventScroll:true});chooseKind(kinds[j]);
  },opts);
  input.addEventListener("input",()=>{if(source){source.state.query=input.value;source.state.page=0;render();}},opts);
  for(const [b,d] of [[prev,-1],[next,1]])b.addEventListener("click",()=>{if(source){source.state.page+=d;render(true);}},opts);
  list.addEventListener("click",e=>{
    const b=e.target.closest("button[data-choice]"),row=b&&visible[Number(b.dataset.choice)];
    if(!source||!row)return;const pick=source.pick;close();pick(row.hit);
  },opts);
  dialog.querySelector("#finderClose").addEventListener("click",close,opts);
  dialog.addEventListener("click",e=>{if(e.target!==dialog)return;const r=dialog.getBoundingClientRect();
    if(e.clientX<r.left||e.clientX>r.right||e.clientY<r.top||e.clientY>r.bottom)close();
  },opts);
  // Keep the twelve painted rows for the visual exit; the native dialog has
  // already released focus. The next open replaces the rows before showing.
  dialog.addEventListener("close",()=>{if(!dialog.open){source=null;visible=[];trigger.setAttribute("aria-expanded","false");}},opts);
  return {close,view(){return dialog.open&&source?{...source.state,query:source.state.query.slice(0,256)}:null;},
    show(v){if(!v){close();return;}open();if(source&&(source.state.page!==v.page||source.state.query!==v.query||source.state.kind!==v.kind)){
      Object.assign(source.state,v);input.value=v.query;render();
    }},destroy(){close();keyboard.destroy();events.abort();}};
}

export function createExplorer(canvas,atlas,positions,project,forms,centers){
  const scene=canvas.parentElement,root=scene.querySelector("#brainLens"),pins=scene.querySelector("#regionPins");
  if(!root||!pins)return null;
  const win=root.querySelector(".lens-window"),deck=root.querySelector("#lensDeck"),shade=root.querySelector(".lens-shade");
  const title=root.querySelector("#lensName"),trail=root.querySelector("#lensTrail");
  const backButton=root.querySelector("#lensBack"),closeButton=root.querySelector("#lensClose"),findButton=root.querySelector("#lensFind");
  const reduce=matchMedia("(prefers-reduced-motion: reduce)");
  const where=positions.map(regionFor),members={},ranked={},adj=new Map(),buttons=new Map();
  const links=i=>adj.get(i)||[],add=(a,b)=>{if(!adj.has(a))adj.set(a,new Set());adj.get(a).add(b);};
  // One selectable neighbor per distinct body (including reciprocal edges);
  // keep the original directed pairs and signed weights intact for the drawing.
  for(const [a,b] of atlas.edges){if(a!==b){add(a,b);add(b,a);}}
  for(const [i,s] of adj)adj.set(i,[...s]);
  for(const k of Object.keys(regions))members[k]=[];
  where.forEach((k,i)=>members[k].push(i));
  const rank=(a,b)=>links(b).length-links(a).length||atlas.nodes[a][0]-atlas.nodes[b][0];
  for(const [k,indices] of Object.entries(members))ranked[k]=indices.filter(i=>links(i).length).sort(rank);
  for(const k of ["left","central","right","vnc"]){
    const b=element("button","atlas-pin");b.type="button";b.dataset.region=k;
    b.setAttribute("aria-label","探索"+regions[k].name);b.setAttribute("aria-haspopup","dialog");
    b.style.setProperty("--lens-accent",regions[k].accent);
    const marker=element("i","");marker.setAttribute("aria-hidden","true");
    b.append(marker,element("span","",regions[k].name));pins.append(b);buttons.set(k,b);
  }
  let stack=[],active=null,lastView=null,opener=null,finishMotion=null,closing=false,mark=null;
  let awaitingLensPress=false;
  // The breadcrumb is a way back, not a record of everything explored.
  // Keep visits when a child window closes; clear them on a new regional tour.
  const visited=new Set();
  function nextStop(candidates){
    // A hub can have nothing but dead ends. Prefer a real path with up to three
    // further unseen hops; use the existing stable ranking to break ties.
    const blocked=new Set(visited);
    function depth(i,hops){
      if(!hops)return 0;
      blocked.add(i);let best=0;
      for(const j of links(i))if(!blocked.has(j)){
        best=Math.max(best,1+depth(j,hops-1));if(best===hops)break;
      }
      blocked.delete(i);return best;
    }
    let next,score=-1;
    for(const i of candidates)if(!visited.has(i)){
      const d=depth(i,3);
      if(d>score){next=i;score=d;}if(d===3)break;
    }
    return next;
  }
  function helpContext(whole){
    const entry=!whole&&stack.at(-1),i=entry?.i,cell=Number.isInteger(i),meta=cell?forms.get(i):null;
    const k=cell?where[i]:entry?.k;
    let partners="";
    if(cell){
      const incoming=new Set(),outgoing=new Set();
      for(const [a,b] of atlas.edges){
        if(b===i&&a!==i&&forms.get(a)?.type)incoming.add(forms.get(a).type);
        if(a===i&&b!==i&&forms.get(b)?.type)outgoing.add(forms.get(b).type);
      }
      const from=[...incoming].slice(0,2).join("、"),to=[...outgoing].slice(0,2).join("、");
      if(getLocale()==="en"){
        const list=s=>s.replaceAll("、",", ");
        if(from&&to)partners="It receives signals from "+list(from)+" and sends signals to "+list(to)+".";
        else if(from)partners="Its inputs include "+list(from)+".";
        else if(to)partners="Its outputs include "+list(to)+".";
      }else if(from&&to)partners="它从 "+from+" 接收消息，也把消息传给 "+to+"。";
      else if(from)partners="给它传来消息的伙伴中，有 "+from+"。";
      else if(to)partners="它把消息传给其他细胞，其中就有 "+to+"。";
    }
    return {kind:cell?"cell":entry?"region":"whole",region:k,group:cell?positions[i][3]:null,
      type:meta?.type,cellClass:meta?.class,superclass:meta?.superclass,partners,accent:regions[k]?.accent||"#b3d5c4"};
  }
  const tmp=new Float64Array(3);
  // Measure the translated pins before moving any of them. In a side view,
  // place each label in the nearest gap above or below the earlier ones.
  function pinRow(placed,x,y,margin,half,height){
    const near=placed.filter(p=>Math.abs(p.x-x)<margin+p.margin);
    const slots=[y,...near.flatMap(p=>[p.y-half-p.half,p.y+half+p.half])];
    const fits=t=>t>=half&&t<=height-half&&near.every(p=>Math.abs(p.y-t)>=half+p.half);
    return slots.filter(fits).sort((a,b)=>Math.abs(a-y)-Math.abs(b-y))[0]??y;
  }
  function update(view){
    lastView=view;
    if(stack.length||closing)return;
    const cx=project(centers.central,view,tmp)[0],w=view.width,h=view.height,placed=[];
    const labels=Array.from(buttons,([k,b])=>({
      k,b,margin:Math.min(w/2,b.offsetWidth/2+5),half:Math.min(h/2,b.offsetHeight/2+5)
    }));
    for(const {k,b,margin,half} of labels){
      const [px,py]=project(centers[k],view,tmp);
      const side=px<cx?-1:1;
      const x=norm(px+(k==="central"?0:k==="vnc"?norm(w*.055,12,55):side*norm(w*.046,8,44)),margin,w-margin);
      const anchor=py+(k==="central"?-1:k==="vnc"?.25:.65)*norm(h*.075,17,45);
      const y=pinRow(placed,x,norm(anchor,half,h-half),margin,half,h);
      placed.push({x,y,margin,half});
      b.style.transform="translate("+x.toFixed(1)+"px,"+y.toFixed(1)+"px) translate(-50%,-50%)";
    }
  }
  const stopped=()=>{if(finishMotion){const finish=finishMotion;finishMotion=null;finish();}};
  function motion(items,done){
    if(reduce.matches||document.hidden||!win.animate){done?.();return;}
    const animations=items.map(([el,frames,ms])=>el.animate(frames,{duration:ms,easing:"cubic-bezier(.27,.08,.17,1)",fill:"both"}));
    let live=true;
    const finish=()=>{
      if(!live)return;live=false;
      animations.forEach(a=>a.cancel());if(finishMotion===finish)finishMotion=null;done?.();
    };
    finishMotion=finish;Promise.all(animations.map(a=>a.finished)).then(finish,finish);
  }
  function focusFrames(el,at){
    const r=el.getBoundingClientRect(),o=client(at,r),dx=o.x-r.left-r.width/2,dy=o.y-r.top-r.height/2;
    return [{transform:'translate('+dx+'px,'+dy+'px) scale('+Math.min(1,26/r.width)+','+Math.min(1,26/r.height)+')',opacity:.38,borderRadius:"5px"},
      {transform:"translate(0,0) scale(1,1)",opacity:1,borderRadius:getComputedStyle(el).borderRadius}];
  }
  function reveal(el,at,ms){
    // One optical sweep belongs to the opening lens. No cell or edge is lit by it.
    return [[el,focusFrames(el,at),ms],[active.sweep,[
      {transform:"translateY(-70%)",opacity:0},{offset:.30,transform:"translateY(-45%)",opacity:.70},
      {offset:.77,transform:"translateY(26%)",opacity:.45},{transform:"translateY(65%)",opacity:0}],ms]];
  }
  function lock(p,color){
    mark?.remove();if(reduce.matches||!win.animate)return;
    const r=root.getBoundingClientRect(),node=element("i","lens-lock");node.setAttribute("aria-hidden","true");
    node.style.left=(p.x-r.left)+"px";node.style.top=(p.y-r.top)+"px";node.style.setProperty("--lens-accent",color);
    root.append(node);mark=node;
    node.animate([{transform:"scale(.6)",opacity:.9},{transform:"scale(1.9)",opacity:0}],{duration:440,easing:"ease-out"}).finished.then(()=>node.remove(),()=>node.remove());
  }
  function describe(entry){
    const k=entry.k,i=entry.i,cell=Number.isInteger(i),r=regions[cell?where[i]:k];
    const choices=cell?[...links(i)].sort(rank):ranked[k].slice(0,48);
    return {kind:cell?"cell":"region",positions,rows:atlas.nodes,edges:atlas.edges,
      members:cell?[i,...choices]:members[k],choices,current:cell?i:null,view:entry.view,accent:r.accent,
      morph:forms.get,morphState:forms.state,groupName:i=>cellNames[positions[i][3]],degree:i=>links(i).length,visited,camera:(entry.camera??={zoom:1,x:0,y:0})};
  }
  function createSheet(entry){
    const data=describe(entry),cell=data.kind==="cell",sheet=element("div","lens-sheet"),map=element("div","lens-map"),foot=element("div","lens-foot");
    const notes=element("div","lens-notes"),label=element("strong","lens-count",
      cell?("图中有 "+data.choices.length+" 个相连神经元"):("图中有 "+format(data.members.length)+" 个神经元"));
    const candidates=cell?data.choices:ranked[entry.k],choice=nextStop(candidates);
    const go=element("button","lens-go");go.type="button";notes.append(label);
    if(cell&&choice===undefined){
      // A repeated press at the same spot must never take the visitor backwards.
      go.textContent="已到本段终点";go.disabled=true;
      let fork=stack.length-2;
      while(fork>0&&!links(stack[fork].i).some(j=>!visited.has(j)))fork--;
      const branch=element("button","lens-branch",fork>0?"回到分岔口":"另选起点");branch.type="button";
      branch.addEventListener("click",()=>toIndex(fork));notes.append(branch);
    }else{
      notes.append(element("span","lens-tip",cell?"拖动旋转，点伙伴继续探索":"点神经元看形态，点神经连接看两端"));
      go.textContent=cell?"沿连接前进":choice!==undefined?"探索神经元":"重新探索";
      go.addEventListener("click",()=>{
        if(choice!==undefined){selectCell(choice,center(go));return;}
        if(!cell&&candidates.length){visited.clear();selectCell(nextStop(candidates),center(go));}
      });
      if(!cell&&!candidates.length)go.disabled=true;
    }
    foot.append(notes,go);sheet.append(map,foot);deck.append(sheet);
    const graph=mountLensMap(map,data,(i,at)=>selectCell(i,at));
    const sweep=element("i","lens-sweep");sweep.setAttribute("aria-hidden","true");map.append(sweep);
    return {sheet,sweep,graph,directory:graph.directory,dismiss:graph.dismiss,refresh(){graph.refresh();},dispose(){graph.destroy();sheet.remove();}};
  }
  function describeHeader(entry){
    const isCell=Number.isInteger(entry.i),k=isCell?where[entry.i]:entry.k;
    win.style.setProperty("--lens-accent",regions[k].accent);
    const type=isCell?forms.get(entry.i)?.type:null;
    const shortType=type&&type.length<=8;
    title.textContent=isCell?(shortType?type+" ":"")+cellNames[positions[entry.i][3]]:regions[k].name;
    trail.textContent=isCell?[regions[k].name,shortType?null:type,"编号 "+atlas.nodes[entry.i][0]].filter(Boolean).join(" / "):"中枢总览";
    win.querySelector("#lensHelp").setAttribute("aria-label","了解"+title.textContent);
    root.dataset.mode=isCell?"cell":"region";root.dataset.region=k;if(findButton)findButton.hidden=isCell;
    if(isCell)root.dataset.bodyId=String(atlas.nodes[entry.i][0]);else delete root.dataset.bodyId;
  }
  function refocus(entry){
    const dest=active?.sheet.querySelector('[data-node="'+entry.remember+'"]');
    (dest||title).focus({preventScroll:true});
  }
  function openRegion(k,p,button){
    if(!lastView||!regions[k]||stack.length||closing)return;
    stopped();
    opener=button||canvas;const view={cy:lastView.cy,sy:lastView.sy,cp:lastView.cp,sp:lastView.sp};
    const at=local(p,scene.getBoundingClientRect()),entry={k,origin:at,view};visited.clear();stack.push(entry);
    awaitingLensPress=true;describeHeader(entry);root.showModal();scene.classList.add("lens-open");pins.inert=canvas.inert=true;
    active=createSheet(entry);title.focus({preventScroll:true});
    const rect=win.getBoundingClientRect(),anchor={x:(p.x-rect.x)/rect.width,y:(p.y-rect.y)/rect.height};
    lock(p,regions[k].accent);
    motion([[shade,[{opacity:0},{opacity:1}],500],...reveal(win,anchor,700)]);
  }
  function selectCell(i,p){
    if(closing||!stack.length||!Number.isInteger(i)||!positions[i])return;
    const parent=stack.at(-1);
    if(Number.isInteger(parent.i)?!links(parent.i).includes(i):where[i]!==parent.k)return;
    const prev=stack.findIndex(e=>e.i===i);
    if(prev>=0){toIndex(prev);return;}
    stopped();
    const old=active;parent.remember=i;visited.add(i);
    const entry={k:parent.k,i,view:parent.view,origin:local(p,deck.getBoundingClientRect())};
    if(stack.length>=48)stack.splice(1,1);stack.push(entry);
    describeHeader(entry);old.sheet.inert=true;old.sheet.setAttribute("aria-hidden","true");
    active=createSheet(entry);refocus(entry);
    lock(p,regions[where[i]].accent);
    motion([[old.sheet,[{opacity:1},{opacity:.28}],450],...reveal(active.sheet,entry.origin,560)],()=>old.dispose());
  }
  function toIndex(idx){
    if(idx<0){close();return;}
    if(closing||idx>=stack.length-1)return;
    stopped();const leaving=stack.at(-1),old=active;stack.length=idx+1;
    const entry=stack.at(-1);active=createSheet(entry);deck.insertBefore(active.sheet,old.sheet);
    describeHeader(entry);old.sheet.inert=true;old.sheet.setAttribute("aria-hidden","true");refocus(entry);
    motion([[old.sheet,focusFrames(old.sheet,leaving.origin).reverse(),390]],()=>old.dispose());
  }
  function back(){if(stack.length&&!closing)toIndex(stack.length-2);}
  // Native dismissals and animated exits must release exactly the same modal state.
  function restoreOverview(){
    if(!stack.length)return;
    finder.close();
    const sheet=active,focus=opener;active=opener=null;stack=[];closing=false;
    delete root.dataset.mode;delete root.dataset.bodyId;delete root.dataset.region;
    scene.classList.remove("lens-open");pins.inert=canvas.inert=win.inert=false;
    if(root.open)root.close();
    sheet?.dispose();mark?.remove();mark=null;
    if(lastView)update(lastView);focus?.focus({preventScroll:true});
  }
  function exitNow(){stopped();restoreOverview();}
  function nativeClosed(){if(!root.open)exitNow();} // Ignore a queued close after a fresh open.
  function settleHidden(){if(document.hidden)stopped();}
  function close(){
    if(!stack.length||closing)return;
    // Reverse from the visible pose if the visitor backs out during entry.
    const style=getComputedStyle(win),first={transform:style.transform,opacity:style.opacity,borderRadius:style.borderRadius};
    const dim=getComputedStyle(shade).opacity;
    stopped();closing=true;win.inert=true;root.focus({preventScroll:true});
    const from=client(stack[0].origin,scene.getBoundingClientRect()),r=win.getBoundingClientRect();
    const at={x:(from.x-r.x)/r.width,y:(from.y-r.y)/r.height};
    const last=focusFrames(win,at)[0];last.opacity=0;
    motion([[win,[first,last],245],[shade,[{opacity:dim},{opacity:0}],245]],restoreOverview);
  }
  function escapeLens(e){
    if(e.defaultPrevented||!stack.length||(e.type==="keydown"&&(e.key!=="Escape"||e.isComposing)))return;
    if(!e.cancelable){exitNow();return;}
    e.preventDefault();e.stopPropagation();
    if(closing){exitNow();return;}
    if(active?.dismiss())return;
    if(stack.length===1)close();else back();
  }
  function pinKey(e){
    const b=e.target.closest(".atlas-pin");if(b && e.detail===0)openRegion(b.dataset.region,center(b),b);
  }
  function pressInLens(){awaitingLensPress=false;}
  function ignoreOpeningTap(e){
    // A pin opens on pointerup. Some touch browsers retarget its ensuing click
    // to the newly opened map, even though no finger went down in that map.
    if(awaitingLensPress&&e.detail>0&&(e.pointerType==="touch"||e.sourceCapabilities?.firesTouchEvents)){
      awaitingLensPress=false;e.preventDefault();e.stopImmediatePropagation();
    }
  }
  root.addEventListener("pointerdown",pressInLens,true);root.addEventListener("click",ignoreOpeningTap,true);
  backButton.addEventListener("click",back);closeButton.addEventListener("click",close);shade.addEventListener("click",close);
  pins.addEventListener("click",pinKey);root.addEventListener("keydown",escapeLens);root.addEventListener("cancel",escapeLens);
  root.addEventListener("close",nativeClosed);reduce.addEventListener("change",stopped);document.addEventListener("visibilitychange",settleHidden);
  const help=createHelp(scene,win,helpContext,stopped);
  const finder=createRegionFinder(findButton,()=>{
    if(closing||!active?.directory)return null;
    stopped();active.dismiss();
    const entry=stack.at(-1),r=regions[entry.k];
    return {...active.directory(),name:r.name,accent:r.accent,state:(entry.finder??={kind:"nodes",query:"",page:0})};
  });
  // Enter exactly the same region -> cell navigation stack as a visitor tap.
  function openCell(i){
    if(!lastView||stack.length||closing||!Number.isInteger(i)||!positions[i])return false;
    const k=where[i],button=buttons.get(k)||canvas,at=center(button);
    openRegion(k,at,button);
    if(stack.at(-1)?.k!==k)return false;
    selectCell(i,at);return stack.at(-1)?.i===i;
  }
  const relabel=()=>{active?.refresh();help.refresh();if(lastView)update(lastView);};
  window.addEventListener('exhibit:language',relabel);
  function publicView(){
    const e=stack.at(-1),v=e?.view;
    return {region:stack[0]?.k??null,path:stack.slice(1).map(row=>row.i),
      basis:v?[v.cy,v.sy,v.cp,v.sp]:null,map:active?.graph.publicView()??null,
      help:help.shown,finder:finder.view()};
  }
  function applyPublicView(s){
    const e=stack.at(-1),path=stack.slice(1).map(row=>row.i);
    if(!s.region){
      if(stack.length){help.close();exitNow();}
    }else if(stack[0]?.k!==s.region||path.length!==s.path.length||s.path.some((i,n)=>i!==path[n])||
        s.basis.some((v,i)=>v!==[e.view.cy,e.view.sy,e.view.cp,e.view.sp][i])){
      if(!regions[s.region]||s.path.some(i=>!positions[i]))return;
      stopped();help.close();finder.close();active?.dispose();
      const [cy,sy,cp,sp]=s.basis,view={cy,sy,cp,sp},origin={x:.5,y:.5};
      const entry={k:s.region,view,origin};
      stack=[entry,...s.path.map(i=>({...entry,i}))];visited.clear();s.path.forEach(i=>visited.add(i));
      opener=buttons.get(s.region)||canvas;closing=false;win.inert=false;
      if(!root.open)root.showModal();scene.classList.add("lens-open");pins.inert=canvas.inert=true;
      describeHeader(stack.at(-1));active=createSheet(stack.at(-1));
    }
    if(active&&s.map)active.graph.applyPublicView(s.map);
    finder.show(s.finder);help.setShown(s.help,!!stack.length);
  }
  return {publicView,applyPublicView,update,openRegion,openCell,vncSignal(on){buttons.get("vnc").classList.toggle("has-spikes",on);},formsChanged(){if(active){active.refresh();describeHeader(stack.at(-1));}help.refresh();},
    get isOpen(){return !!stack.length;},destroy(){
    window.removeEventListener("exhibit:language",relabel);finder.destroy();help.destroy();stopped();active?.dispose();mark?.remove();pins.replaceChildren();scene.classList.remove("lens-open");pins.inert=canvas.inert=false;if(root.open)root.close();
    backButton.removeEventListener("click",back);closeButton.removeEventListener("click",close);shade.removeEventListener("click",close);
    pins.removeEventListener("click",pinKey);root.removeEventListener("keydown",escapeLens);root.removeEventListener("cancel",escapeLens);
    root.removeEventListener("pointerdown",pressInLens,true);root.removeEventListener("click",ignoreOpeningTap,true);
    root.removeEventListener("close",nativeClosed);reduce.removeEventListener("change",stopped);document.removeEventListener("visibilitychange",settleHidden);
  }};
}
