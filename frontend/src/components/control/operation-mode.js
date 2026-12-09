// Body controls belong to one operator. The atlas, chat and navigation stay independent.
import {t} from '../../shared/locale.js';
import {bindOperatorSettings} from './operator-settings.js';

const phases = {
  observing:'正在观察', thinking:'正在想下一步', waiting:'安静观察', move:'正在移动', gesture:'正在表演',
  visitor:'正在回应观众', await_idle:'等待设备空闲，不会重发上一步',
  venue_forecast:'正在查天气预报', brain_region_quiz:'正在出脑区谜题', compare_cell_types:'正在比较细胞',
  venue_weather:'正在查展馆天气', science_news:'正在找科学新闻', source_unavailable:'暂时查不到，换个话题', stage_changed:'机身状态已变化，正在重新选择',
  expression:'正在做表情', speak:'点点播报', share:'点点播报', subtitle:'点点字幕', unavailable:'暂时连不上模型，稍后再试',
};

export function bindOperationMode(client) {
  const note=document.querySelector('#operationNote'), phase=note.querySelector('strong'), caption=note.querySelector('span');
  const bank=document.querySelector('.pilot-bank'), mask=document.querySelector('#manualMask');
  let current, locked=false;
  const settings=bindOperatorSettings(client);
  function render() {
    note.hidden=!locked;
    if(note.hidden)return;
    const title=t('点点自主中')+' · '+t(phases[current.phase]||'正在观察');
    const detail=['speak','share','subtitle'].includes(current.phase)
      ?current.caption:t(current.caption||'');
    if(phase.textContent!==title) phase.textContent=title;
    if(caption.textContent!==detail) caption.textContent=detail;
  }
  function sync(operation, connected, session, ready, walking, version, tracking) {
    // An incomplete snapshot cannot grant control.
    if(!operation?.revision)return !current || locked;
    current=operation;
    settings(operation,connected,session,ready,walking,version,tracking);
    client.setRevision(operation?.revision);
    const free=operation?.mode==='free';
    if (free!==locked) {
      locked=free;document.body.toggleAttribute('data-autonomous',free);
      note.hidden=!free;
    }
    if(bank) {
      bank.toggleAttribute('data-manual-locked',free);
      for(const el of bank.querySelectorAll(':scope > .pad,:scope > .direction-well'))el.inert=free;
      mask.hidden=!free;
      const label=t('自由模式中，无法人工控制');
      if(mask.firstElementChild.textContent!==label)mask.firstElementChild.textContent=label;
    }
    render();
    return free;
  }
  window.addEventListener('exhibit:language',render);
  return sync;
}
