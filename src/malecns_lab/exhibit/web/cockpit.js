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
  async function choose(item){
    if(faceBusy||!online||(state.mode==='real'&&!available))return;
    const ticket=++faceEpoch;faceBusy=true;syncKeys();text($('faceNote'),'');
    try{
      const response=await post('face',{face:item.key,session:state.session});
      if(ticket!==faceEpoch)return;
      if(response.status==='preview'&&state.mode==='dev'){
        preview.hidden=false;text($('previewTitle'),'预览 · '+item.label);
        video.src='/static/faces/'+item.key+'.mp4';video.muted=true;await video.play();
      }else if(response.status==='accepted'&&state.mode==='real'){
        text($('faceNote'),'头屏已接收「'+item.label+'」');
      }else throw Error();
    }catch{if(ticket===faceEpoch){if(!preview.hidden)closePreview();text($('faceNote'),state.mode==='real'?'未收到头屏确认':'表情预览暂不可用');}}
    finally{if(ticket===faceEpoch){faceBusy=false;syncKeys();}}
  }
  function mount(){
    const venue=state.environment==='production';$('gestureTab').hidden=venue;
    $('faceActions').replaceChildren(...(state.faces||[]).map(item=>{
      const b=document.createElement('button'),face=document.createElement('span'),pic=document.createElement('img'),name=document.createElement('span');
      b.type='button';b.dataset.face=item.key;b.className='arcade-key face-key';face.className='key-face';
      pic.alt='';pic.src='/static/faces/'+item.key+'.png';name.textContent=item.label;face.append(pic,name);b.append(face);
      b.onclick=()=>choose(item);return b;
    }));
    pick(venue?'faces':'gestures');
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
      const path=real?'/api/camera.jpg?session='+encodeURIComponent(session):'/api/frame.png';
      const r=await fetch(path,{cache:'no-store',signal:control.signal});
      if(!r.ok)throw Error();
      const ttl=real?Number(r.headers.get('X-Frame-Ttl-Ms')):1900;
      if(!Number.isFinite(ttl)||ttl<=0)throw Error();
      temp=URL.createObjectURL(await r.blob());const check=new Image();check.src=temp;await check.decode();
      const left=Math.min(ttl,real?850:1900)-(performance.now()-started);
      if(current!==epoch||control.signal.aborted||left<=0)throw Error();
      const old=objectUrl;objectUrl=temp;temp=null;image.src=objectUrl;
      image.hidden=false;standby.hidden=true;displayed=true;if(old)URL.revokeObjectURL(old);
      clearTimeout(expiry);expiry=setTimeout(clearFrame,left);
    }catch{if(current===epoch&&displayed)clearFrame();}
    finally{clearTimeout(timer);if(temp)URL.revokeObjectURL(temp);if(request===control)request=null;}
  }
  let clock;
  function startPoll(){
    clearInterval(clock);if(channel){poll();clock=setInterval(poll,state.mode==='real'?220:380);}
  }
  function sync(s,connected){
    const changed=instance!==s.instance||session!==s.session||(!connected&&online);
    state=s;online=connected;
    available=online&&!s.halted&&s.target_status==='ready'&&s.brain==='ready';
    if(changed){++faceEpoch;faceBusy=false;text($('faceNote'),'');if(!preview.hidden)closePreview();}
    if(instance!==s.instance){mount();instance=s.instance;}
    session=s.session;syncKeys();
    const real=s.mode==='real';document.body.dataset.cameraKind=real?'real':'sim';
    standby.querySelector('.camera-reticle').hidden=!real;
    image.alt=real?'灵犀 X2 前置相机实时视野':'灵犀 X2 的实时仿真画面';
    const looking=real?['starting','waiting','ready'].includes(s.target_status):s.target_status==='ready';
    const next=online&&session&&looking&&!document.hidden?s.mode+':'+session:'';
    if(next!==channel){resetCamera(next);startPoll();}
    text($('cameraNote'),real?
      (!connected?'正在连接展台':!session||s.target_status==='off'?'开始体验后查看机器人视野':looking?'等待相机画面':'相机未连接'):
      !connected?'正在连接展台':s.target_status==='off'?'点「开始体验」唤醒机器人':s.target_status==='error'?'仿真画面未连接':s.target_status==='ready'?'正在接收画面':'机器人正在准备');
  }
  const visibility=()=>{if(state)sync(state,online);};
  document.addEventListener('visibilitychange',visibility);
  return {sync,destroy(){resetCamera('');clearInterval(clock);++faceEpoch;if(!preview.hidden)closePreview();document.removeEventListener('visibilitychange',visibility);}};
}
