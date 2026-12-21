// The PIN and the uncommitted choice belong to this dialog, never to the shared screen state.
import {bindTouchKeyboard} from '../display/touch-keyboard.js';
import {message} from '../shared/message.js';
import {getLocale, t} from '../../shared/locale.js';

const hints = {
  manual_bounded:'手动方向键在 6 × 4 米标定区内有效。',
  manual_open:'未标定也可手动行走、做动作和跳舞。请清空场地，由工作人员持手柄看护。',
  autonomous:'X 在标定区内自主活动。访客可以提问，不能指挥动作。',
};

export function bindOperatorSettings(client) {
  const button=document.querySelector('#operationSwitch'), dialog=document.querySelector('#operationDialog');
  if (!button || !dialog) return () => {};
  const find=selector=>dialog.querySelector(selector);
  const form=find('#operationForm'), pin=find('#operationPin'), submit=find('[data-enable]');
  const keyboard=bindTouchKeyboard(pin);
  const center=find('[data-center]'), cancel=find('[data-cancel]'), menu=find('[data-settings]');
  const radios=[...menu.querySelectorAll('input[name="profile"]')];
  let state, entry, choice, timer, stage='pin', secret='', notice='', pending=false;
  const current=()=>state.op.mode==='free'?'autonomous':state.walking==='open'?'manual_open':'manual_bounded';
  const show=(node,text)=>{if(node.textContent!==t(text))node.textContent=t(text);};
  const arm=()=>{clearTimeout(timer);timer=setTimeout(lock,120000);};
  const focus=()=> (stage==='pin'?pin:stage==='center'?cancel:(radios.find(r=>r.checked && !r.disabled) || center || cancel)).focus({preventScroll:true});
  function paint() {
    button.disabled=!state?.online || !state.op || pending;
    if (!entry) return;
    keyboard.sync(stage!=='pin' || pending);
    form.hidden=stage!=='pin';menu.hidden=stage!=='settings';
    const recenter=stage==='center', brief=find('[data-brief]'), status=find('[role=status]');
    brief.hidden=!recenter;
    show(brief,'请让机器人在场地中心站稳，面朝场地正前方。确认后，当前位置为 (0, 0)，当前朝向为 0°。');
    show(find('h2'),recenter?'标定场地中心和朝向？':'临时设置');
    show(cancel,recenter?'返回':'关闭');
    show(submit,stage==='pin'?'进入设置':recenter?'确认标定':'应用选择');
    show(find('[data-profile-help]'),hints[choice]);
    show(find('[data-center-help]'),current()==='autonomous'?'切回人工模式后可标定原点。':!state.ready || state.tracking==='waiting'?'定位就绪后可标定原点。':'以当前位置和朝向标定场地。');
    status.hidden=!notice;show(status,notice);
    for(const item of dialog.querySelectorAll('button,input')) item.disabled=pending;
    for(const radio of radios) {
      radio.checked=radio.value===choice;
      radio.disabled=pending || !state.online || (!state.ready && state.tracking!=='uncalibrated' && radio.value!==current());
    }
    center.disabled=pending || !state.online || current()==='autonomous' || !state.ready || state.tracking==='waiting';
    submit.disabled=pending || !state.online || (recenter && center.disabled) || (stage==='settings' && (choice===current() || radios.find(r=>r.checked).disabled));
  }
  function reset() {
    clearTimeout(timer);entry=null;secret='';pin.value='';notice='';stage='pin';
  }
  function lock() {
    reset();entry=Symbol();choice=current();paint();
  }
  function close() {
    reset();
    if(dialog.open){dialog.close();button.focus({preventScroll:true});}
  }
  function start() {
    if(!state?.online || !state.op || pending || dialog.open)return;
    lock();dialog.showModal();arm();
  }
  async function execute() {
    if(!entry || pending || submit.disabled)return;
    const snapshot=entry, step=stage, password=step==='pin'?pin.value:secret;
    const {session,op:{revision},version}=state;
    pin.value='';notice='';pending=true;paint();
    try {
      if(step==='pin') {
        await client.post('operator-settings',{pin:password});
        if(snapshot===entry){secret=password;choice=current();stage='settings';}
      } else if(step==='settings') {
        await client.post('operation-mode',{profile:choice,pin:password,session,
          revision,walking_revision:version,confirmed:true,language:getLocale()});
        if(snapshot===entry)close();
      } else {
        await client.post('arena/calibrate',{alignment:'forward',pin:password,revision,session,confirmed:true});
        if(snapshot===entry){stage='settings';notice='原点已标定';}
      }
    } catch(error) {
      if(snapshot===entry){notice=error.message; if(step==='settings')message.error(notice,{key:'profile'});}
    } finally {
      pending=false;paint();
      if(snapshot===entry){arm();focus();}
    }
  }
  button.addEventListener('click',start);
  form.addEventListener('submit',e=>{e.preventDefault();execute();});
  submit.addEventListener('click',()=>{if(stage==='pin')form.requestSubmit();else execute();});
  for(const radio of radios)radio.addEventListener('change',()=>{
    if(radio.value!=='manual_open' && state.tracking==='uncalibrated'){
      choice=current();message.info('请先在设置中标定场地中心和正前方',{key:'profile'});
    }else choice=radio.value;
    notice='';paint();arm();
  });
  center.addEventListener('click',()=>{stage='center';notice='';paint();arm();focus();});
  cancel.addEventListener('click',()=>{if(stage==='center'){stage='settings';notice='';paint();arm();focus();}else close();});
  find('[data-close]').addEventListener('click',close);
  dialog.addEventListener('close',()=>{if(!dialog.open){reset();button.focus({preventScroll:true});}});
  dialog.addEventListener('input',arm);
  dialog.addEventListener('pointerdown',arm);
  document.addEventListener('visibilitychange',()=>{if(document.hidden && entry)lock();});
  window.addEventListener('pagehide',close);
  window.addEventListener('exhibit:language',paint);
  return (op,online,session,ready,walking,version,tracking)=>{
    const previous=state;
    state={op,online,session,ready,walking,version,tracking};
    // The dialog belongs to this panel. A selection or calibration belongs to one connection.
    if(entry && stage!=='pin') {
      const linkChanged=online!==previous.online || session!==previous.session;
      const changed=op.revision!==previous.op.revision || version!==previous.version;
      if(linkChanged || changed || (stage==='center' && (!ready || tracking==='waiting'))) {
        if(linkChanged || stage==='center')entry=Symbol();
        notice=stage==='center' || choice!==current()?'控制连接已更换':'';
        choice=current();stage='settings';
      }
    }
    paint();
  };
}
