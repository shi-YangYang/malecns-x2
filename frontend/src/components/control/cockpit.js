import {setupArenaMap} from './arena-map.js';
import { t } from '../../shared/locale.js';
import {cameraFrame, FaceRequestError} from '../../api/exhibit-client.js';
import {message} from '../shared/message.js';

// Connect-only scheduler. Render/SSE events, multiple visibility changes and a slow
// request all share one timer. A server retry deadline is authoritative across tabs.
export function panelConnection(ensure, eligible, {now=()=>performance.now(), later=setTimeout, cancel=clearTimeout}={}){
  let timer=null, due=0, inFlight=false, disposed=false, failures=0, generation=0;
  function sync(ready=false){
    if(ready){if(inFlight)generation++;failures=0;due=0;}
    if(disposed||!eligible()){
      if(timer!==null){cancel(timer);timer=null;}
      return;
    }
    if(timer!==null||inFlight)return;
    timer=later(async()=>{
      timer=null;
      if(disposed||!eligible())return;
      inFlight=true;
      const attempt=generation;
      const delay=[5000,10000,20000,30000][Math.min(failures++,3)];
      try{
        const reply=await ensure();
        if(attempt===generation)due=now()+Math.max(1000,reply.retry_after_ms||delay);
      }catch{if(attempt===generation)due=now()+delay;}
      finally{inFlight=false;sync();}
    },Math.max(0,due-now()));
  }
  return {sync,destroy(){disposed=true;sync();}};
}

// A normal UP ends the input lock, not necessarily the robot's motion.
export function panelLocks({localHeld,localReleased,remoteDrive,normalRelease,preset,face}) {
  const held=!!(localHeld || (remoteDrive && !normalRelease && !localReleased));
  return {drive:held, preset:!!(held || preset || face), face:!!(held || preset)};
}

export function actionNotice(mode, d) {
  const reason = d?.message;
  if (d?.end === 'link_lost') return '无线连接中断，没收到机器人最后的回执。正在自动重连。';
  if (d?.receipt_recovered && d?.stopped) return '机器人已回报停稳。无线连接正在恢复。';
  if (d?.end === 'arena_boundary' && typeof reason === 'string') return reason;
  if (d?.phase === 'yielded') return '手柄已接管。等机器人站稳，再重新按方向键。';
  if (
    d?.phase !== 'failed' &&
    ['pointer_cancel', 'lost_capture', 'contact_lost', 'left_key', 'focus_lost', 'page_hidden'].includes(
      d?.input_cause,
    )
  )
    return '触摸或焦点已离开，本次按住已结束。松开后重新按住。';
  if (d?.phase === 'not_started' && typeof reason === 'string') return reason;
  if (mode === 'real' && typeof reason === 'string') {
    if (d.phase === 'failed') {
      if (reason === '未确认真机停稳') return '已停止发送移动指令，尚未收到停稳回执。';
      if (reason === '预设期间底盘未停稳') return '机器人未确认站稳，本次动作未记为完成。';
      if (reason === '动作已播放，未确认机器人停稳' || reason === '已检测到动作，未收到播放器结束反馈') return reason;
    }
    if (reason.includes('起步') || reason.includes('持续行走')) return '机器人没能持续行走，本轮已结束。';
    if (reason.includes('首条指令未收到')) return '机器人没有确认本次控制权，本轮已结束。';
    if (reason.includes('偏航')) return '机器人偏离了开始时的朝向，已停止发送方向指令。';
    // An ordinary short tap can stop before measurable travel. Its confirmed
    // standstill belongs in the round history, not a warning on the control deck.
    if (reason.startsWith('已停稳，未确认') &&
        !(d.phase === 'stopped' && d.stopped === true && d.end === 'release')) return reason;
  }
  return d?.phase === 'failed' ? '这次没能确认动作完成，请稍后再试。' : '';
}

// The badge describes the control connection, not the current action or camera frame.
function connectionBadge(s, online) {
  if (!online) return ['connecting', '连接中', '正在连接展台'];
  if (s.halted) return ['blocked', '已暂停', '控制暂不可用，请联系现场工作人员'];
  if (s.brain === 'error') return ['offline', '暂不可用', '脑模型尚未就绪'];
  if (s.target_status === 'ready' && s.brain === 'ready')
    return ['connected', '已连接', s.mode === 'real' ? '已连接机器人' : '已连接仿真'];
  if (s.target_status === 'waiting' && s.wireless_connected === true)
    return ['connected', '已连接', s.target_error || '已连接机器人，正在等待动作就绪'];
  if (s.target_status === 'error' && s.environment !== 'production')
    return ['offline', '未连接', s.target_error || '仿真未连接'];
  return ['connecting', '连接中', s.target_error || '正在等待连接就绪'];
}

// Media never submits an action or renews a direction key.
const $=id=>document.getElementById(id);
export function setupCockpit(post,onBusyChange){
  if(!$('camera'))return null;
  const arenaMap=setupArenaMap($('arenaMap'));
  let state,online=false,available=false,instance,session,tab='gestures',faceEpoch=0,faceBusy=false;
  const faceClipMs=3000;
  let previewEpoch=0, motionBusy=false, clipTimer, previewTimer;
  let channel='',epoch=0,request,objectUrl,expiry,discard,recovered,displayed=false;
  const video=$('previewFilm'), preview=$('facePreview'), image=$('camera'), standby=$('cameraOff');
  const text=(el,value)=>{if(el.textContent!==t(value))el.textContent=value;};
  function closePreview(){
    ++previewEpoch;clearTimeout(previewTimer);video.onended=video.onerror=null;
    preview.hidden=true;video.pause();video.removeAttribute('src');video.removeAttribute('poster');video.load();
    message.dismiss('face-preview');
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
    for(const b of $('faceActions').children)b.disabled=!online||motionBusy||faceBusy||state.face_busy||(state.mode==='real'&&!available);
  }
  function playPreview(item) {
    const ticket = ++previewEpoch, asset = '/static/faces/' + item.key;
    message.dismiss('face-preview');
    text($('previewTitle'), '表情预览 · ' + item.label);
    video.poster = asset + '.png';
    preview.hidden = false;
    const finish=()=>{if(ticket===previewEpoch)closePreview();};
    function closeAfter(ms){clearTimeout(previewTimer);previewTimer=setTimeout(finish,ms);}
    // Prefer the real end of playback; stalled media may never emit ended or error.
    video.onended=()=>{if(video.ended)finish();};
    closeAfter(2*faceClipMs);
    function stillFrame() {
      if (ticket !== previewEpoch || !video.hasAttribute('src')) return;
      video.onended=video.onerror=null;
      closeAfter(faceClipMs);
      video.removeAttribute('src');
      video.load();
      message.info('动画暂不可播放，已显示表情图。', {key:'face-preview'});
    }
    video.onerror = stillFrame;
    video.muted = true;
    video.src = asset + '.mp4';
    video.play().catch(stillFrame);
  }
  function agentPreview(event){
    const item=state?.faces?.find(x=>x.key===event.face);
    if(!item||event.session!==state.session||event.expires*1000<=Date.now()||document.hidden)return;
    pick('faces');playPreview(item);
  }
  async function choose(item) {
    if (faceBusy || motionBusy || state.face_busy || !online || (state.mode === 'real' && !available)) return;
    const ticket = ++faceEpoch;
    const real = state.mode === 'real';
    faceBusy = true; syncKeys(); onBusyChange();
    let playing=false;
    try {
      const reply = await post('face', {face:item.key, session:state.session, ...(!real && {preview_only:true})});
      if (ticket !== faceEpoch) return;
      if (reply?.status !== (real?'accepted':'preview')) throw new FaceRequestError();
      playing=true;
      clipTimer=setTimeout(()=>{if(ticket===faceEpoch){faceBusy=false;syncKeys();onBusyChange();}},faceClipMs);
      if(tab==='faces')playPreview(item);
      if (real && reply.speech_accepted===false) message.info('表情已接收，语音未确认。',{key:'face'});
      else if (real) message.success('头屏已接收「' + item.label + '」。', {key:'face'});
    } catch (error) {
      if (ticket === faceEpoch) message.error(error instanceof FaceRequestError ? error.message :
        '表情状态未知，请先看一下机器人头屏。', {key:'face'});
    } finally {
      if (!playing && ticket === faceEpoch) { faceBusy = false; syncKeys(); onBusyChange(); }
    }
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
    clearTimeout(expiry);clearTimeout(discard);clearTimeout(recovered);recovered=null;
    $('cameraSignal').hidden=true;delete image.dataset.stale;displayed=false;image.hidden=true;standby.hidden=false;image.removeAttribute('src');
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
      clearTimeout(expiry);clearTimeout(discard);delete image.dataset.stale;
      if(real&&!$('cameraSignal').hidden&&!recovered){
        recovered=setTimeout(()=>{recovered=null;$('cameraSignal').hidden=true;},1200);
      }
      expiry=setTimeout(()=>{
        if(!real){clearFrame();return;}
        // A delayed view is explicitly marked, never presented as live. Keep
        // its layout through short radio gaps; erase it on timeout or new session.
        clearTimeout(recovered);recovered=null;
        image.dataset.stale='';$('cameraSignal').hidden=false;
        discard=setTimeout(clearFrame,5000);
      },left);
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
  function sync(s,connected,bodyBusy=motionBusy){
    arenaMap.sync(s,connected);
    motionBusy=bodyBusy;
    const newSession=instance!==s.instance||session!==s.session;
    const changed=newSession||(!connected&&online);
    state=s;online=connected;
    available=online&&!s.halted&&s.target_status==='ready'&&s.brain==='ready';
    if(changed){clearTimeout(clipTimer);++faceEpoch;faceBusy=false;message.dismiss('face');}
    if(newSession&&!preview.hidden)closePreview();
    const badge=$('readiness'), [tone, caption, detail]=connectionBadge(s, connected);
    if(badge.dataset.state!==tone)badge.dataset.state=tone;
    if(badge.title!==t(detail))badge.title=detail;
    text(badge,caption);
    if(instance!==s.instance){mount();instance=s.instance;}
    session=s.session;syncKeys();
    const real=s.mode==='real';document.body.dataset.cameraKind=real?'real':'sim';
    standby.querySelector('.camera-reticle').hidden=!real;
    image.alt=real?'灵犀 X2 前置相机实时视野':'灵犀 X2 的实时仿真画面';
    const looking=real?['starting','waiting','ready'].includes(s.target_status):s.target_status==='ready';
    const next=(online||real)&&session&&looking&&!document.hidden?s.mode+':'+session:'';
    if(next!==channel){resetCamera(next);startPoll();}
    text($('cameraNote'),real?'等待相机画面':s.target_status==='error'?'仿真暂无画面':'等待仿真画面');
  }
  const visibility=()=>{if(state)sync(state,online);};
  document.addEventListener('visibilitychange',visibility);
  return {sync,agentPreview,get pending(){return faceBusy;},destroy(){arenaMap.destroy();clearTimeout(clipTimer);resetCamera('');clearInterval(clock);++faceEpoch;if(!preview.hidden)closePreview();document.removeEventListener('visibilitychange',visibility);}};
}
