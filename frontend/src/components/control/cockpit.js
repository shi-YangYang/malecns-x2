import {cameraFrame, FaceRequestError} from '../../api/exhibit-client.js';
import {message} from '../shared/message.js';

// Connect-only scheduler. Render/SSE events, multiple visibility changes and a slow
// request all share one timer. A server retry deadline is authoritative across tabs.
export function panelConnection(ensure, eligible, {now=()=>performance.now(), later=setTimeout, cancel=clearTimeout}={}){
  let timer=null, due=0, inFlight=false, disposed=false, failures=0;
  function sync(ready=false){
    if(ready){failures=0;due=0;}
    if(disposed||!eligible()){
      if(timer!==null){cancel(timer);timer=null;}
      return;
    }
    if(timer!==null||inFlight)return;
    timer=later(async()=>{
      timer=null;
      if(disposed||!eligible())return;
      inFlight=true;
      const delay=[5000,10000,20000,30000][Math.min(failures++,3)];
      try{
        const reply=await ensure();
        due=now()+Math.max(1000,reply.retry_after_ms||delay);
      }catch{due=now()+delay;}
      finally{inFlight=false;sync();}
    },Math.max(0,due-now()));
  }
  return {sync,destroy(){disposed=true;sync();}};
}

// Media never submits an action or renews a direction key.
const $=id=>document.getElementById(id);
export function setupCockpit(post){
  if(!$('camera'))return null;
  let state,online=false,available=false,instance,session,tab='gestures',faceEpoch=0,faceBusy=false;
  let channel='',epoch=0,request,objectUrl,expiry,displayed=false;
  const video=$('previewFilm'), preview=$('facePreview'), image=$('camera'), standby=$('cameraOff');
  const text=(el,t)=>{if(el.textContent!==t)el.textContent=t;};
  function closePreview(){
    preview.hidden=true;video.pause();video.removeAttribute('src');video.load();
  }
  $('closePreview').onclick=()=>{closePreview();if(!document.activeElement||document.activeElement===$('closePreview')||document.activeElement===document.body)
    $('faceActions').querySelector('button:enabled')?.focus({preventScroll:true});};
  function pick(which){
    tab=which;
    for(const [key,panel,button] of [['gestures','gestureShelf','gestureTab'],['faces','faceShelf','faceTab']]){
      $(panel).hidden=which!==key;$(button).setAttribute('aria-pressed',String(which===key));
    }
    if(which!=='faces'&&!preview.hidden)closePreview();
  }
  $('gestureTab').onclick=()=>pick('gestures');$('faceTab').onclick=()=>pick('faces');
  function syncKeys(){
    for(const b of $('faceActions').children)b.disabled=!online||faceBusy||(state.mode==='real'&&!available);
  }
  async function playPreview(item){
    preview.hidden=false;text($('previewTitle'),'预览 · '+item.label);
    video.src='/static/faces/'+item.key+'.mp4';video.muted=true;await video.play();
  }
  function agentPreview(event){
    const item=state?.faces?.find(x=>x.key===event.face);
    if(!item||state.mode!=='dev'||event.session!==state.session||event.expires*1000<=Date.now()||document.hidden)return;
    const ticket = faceEpoch;
    pick('faces');playPreview(item).catch(()=>{
      if(ticket!==faceEpoch || tab!=='faces' || preview.hidden)return;
      closePreview();message.error('表情预览暂不可用。', {key:'face'});
    });
  }
  async function choose(item){
    if(faceBusy||!online||(state.mode==='real'&&!available))return;
    const ticket=++faceEpoch;faceBusy=true;syncKeys();
    try{
      const response=await post('face',{face:item.key,session:state.session});
      if(ticket!==faceEpoch)return;
      if(response.status==='preview'&&state.mode==='dev'){
        await playPreview(item);
      }else if(response.status==='accepted'&&state.mode==='real'){
        message.success('头屏已接收「'+item.label+'」。', {key:'face'});
      }else throw new FaceRequestError();
    }catch(error){
      if(ticket===faceEpoch && tab==='faces'){
        if(!preview.hidden)closePreview();
        const notice=state.mode!=='real'?'表情预览暂不可用。':
          error instanceof FaceRequestError?error.message:'表情状态未知，请先看一下机器人头屏。';
        message.error(notice, {key:'face'});
      }
    }
    finally{if(ticket===faceEpoch){faceBusy=false;syncKeys();}}
  }
  function mount(){
    $('faceActions').replaceChildren(...(state.faces||[]).map(item=>{
      const b=document.createElement('button'),face=document.createElement('span'),pic=document.createElement('img'),name=document.createElement('span');
      b.type='button';b.dataset.face=item.key;b.className='arcade-key face-key';face.className='key-face';
      pic.alt='';pic.src='/static/faces/'+item.key+'.png';name.textContent=item.label;face.append(pic,name);b.append(face);
      b.onclick=()=>choose(item);return b;
    }));
    pick('gestures');
  }
  function clearFrame(){
    clearTimeout(expiry);displayed=false;image.hidden=true;standby.hidden=false;image.removeAttribute('src');
    if(objectUrl){URL.revokeObjectURL(objectUrl);objectUrl=null;}
  }
  function resetCamera(next){
    ++epoch;channel=next;request?.abort();request=null;clearFrame();
  }
  async function poll(){
    if(!channel||request||document.hidden)return;
    const current=epoch, control=new AbortController();request=control;
    const real=state.mode==='real',started=performance.now();
    const timer=setTimeout(()=>control.abort(),real?920:1600);let temp;
    try{
      const r=await cameraFrame(real,session,control.signal);
      if(!r.ok)throw Error();
      const ttl=real?Number(r.headers.get('X-Frame-Ttl-Ms')):1900;
      if(!Number.isFinite(ttl)||ttl<=0)throw Error();
      // TTL is measured *after* the server has fetched the JPEG. Count the
      // HTTP transit and local decode, not the same Wi-Fi trip a second time.
      const work=real?Number(r.headers.get('X-Frame-Work-Ms')):0;
      const prepaid=Number.isFinite(work)?Math.max(0,Math.min(work,performance.now()-started)):0;
      temp=URL.createObjectURL(await r.blob());const check=new Image();check.src=temp;await check.decode();
      const left=Math.min(ttl,real?850:1900)-(performance.now()-started-prepaid);
      if(current!==epoch||control.signal.aborted||left<=0)throw Error();
      const old=objectUrl;objectUrl=temp;temp=null;image.src=objectUrl;
      image.hidden=false;standby.hidden=true;displayed=true;if(old)URL.revokeObjectURL(old);
      clearTimeout(expiry);expiry=setTimeout(clearFrame,left);
      return true;
    }catch{
      // One missed real frame is not a disconnect. Its predecessor still has
      // its original expiry timer; never rearm that timer on a miss.
      if(!real&&current===epoch&&displayed)clearFrame();
    }
    finally{clearTimeout(timer);if(temp)URL.revokeObjectURL(temp);if(request===control)request=null;}
  }
  let clock;
  function startPoll(){
    clearTimeout(clock);
    if(!channel)return;
    if(state.mode!=='real'){poll();clock=setInterval(poll,380);return;}
    // Keep at most one image in flight. A slow capture drops a refresh slot,
    // not the last frame's expiry or the next control heartbeat.
    const ticket=epoch;
    async function tick(){
      if(ticket!==epoch||!channel||document.hidden)return;
      const start=performance.now(),fresh=await poll();
      if(ticket===epoch&&channel&&!document.hidden){
        clock=setTimeout(tick,Math.max(12,(fresh||displayed?100:220)-(performance.now()-start)));
      }
    }
    tick();
  }
  function sync(s,connected){
    const changed=instance!==s.instance||session!==s.session||(!connected&&online);
    state=s;online=connected;
    available=online&&!s.halted&&s.target_status==='ready'&&s.brain==='ready';
    if(changed){++faceEpoch;faceBusy=false;message.dismiss('face');if(!preview.hidden)closePreview();}
    if(instance!==s.instance){mount();instance=s.instance;}
    session=s.session;syncKeys();
    const real=s.mode==='real';document.body.dataset.cameraKind=real?'real':'sim';
    standby.querySelector('.camera-reticle').hidden=!real;
    image.alt=real?'灵犀 X2 前置相机实时视野':'灵犀 X2 的实时仿真画面';
    const looking=real?['starting','waiting','ready'].includes(s.target_status):s.target_status==='ready';
    const next=online&&session&&looking&&!document.hidden?s.mode+':'+session:'';
    if(next!==channel){resetCamera(next);startPoll();}
    text($('cameraNote'),real?
      (!connected?'正在连接展台':!session||s.target_status==='off'?'正在连接机器人相机':looking?'等待相机画面':'相机未连接'):
      !connected?'正在连接展台':s.target_status==='off'?'正在连接仿真':s.target_status==='error'?'仿真画面未连接':s.target_status==='ready'?'正在接收画面':'机器人正在准备');
  }
  const visibility=()=>{if(state)sync(state,online);};
  document.addEventListener('visibilitychange',visibility);
  return {sync,agentPreview,destroy(){resetCamera('');clearInterval(clock);++faceEpoch;if(!preview.hidden)closePreview();document.removeEventListener('visibilitychange',visibility);}};
}
