// The visual library follows the same category rail as movements. Changing a group
// only browses posters: it never plays a film or acquires robot control.
import {registerFaceLabels} from '../../shared/locale-copy.js';

export function mountFaceShelf(items, choose) {
  const rail=document.getElementById('faceGroups'), grid=document.getElementById('faceActions');
  registerFaceLabels(items);
  const groups=[...new Set(items.map(item=>item.group || '招牌'))];
  const tabs=groups.map((group,i)=>{
    const b=document.createElement('button');
    b.type='button'; b.id='face-group-'+i; b.className='picker-option'; b.textContent=group;
    b.setAttribute('role','tab'); b.setAttribute('aria-controls',grid.id);
    b.onclick=()=>select(i);
    b.onkeydown=e=>{
      const next={ArrowLeft:(i+groups.length-1)%groups.length, ArrowRight:(i+1)%groups.length,
                  Home:0, End:groups.length-1}[e.key];
      if(next!==undefined){e.preventDefault();select(next);tabs[next].focus();}
    };
    return b;
  });
  const buttons=items.map(item=>{
    const b=document.createElement('button'), face=document.createElement('span'),
          pic=document.createElement('img'), label=document.createElement('span');
    b.type='button';b.dataset.face=item.key;b.className='arcade-key face-key';face.className='key-face';
    b.hidden=true;pic.alt='';pic.loading='lazy';pic.width=320;pic.height=192;
    pic.src='/static/faces/'+item.key+'.png';label.textContent=item.label;
    face.append(pic,label);b.append(face);b.onclick=()=>choose(item);return b;
  });
  function select(i) {
    if (!tabs[i]) return;
    tabs.forEach((b,j)=>{b.tabIndex=i===j?0:-1;b.setAttribute('aria-selected',String(i===j));});
    rail.style.setProperty('--choice-index',i);
    grid.setAttribute('aria-labelledby',tabs[i].id);
    buttons.forEach((b,j)=>{b.hidden=(items[j].group || '招牌')!==groups[i];});
    grid.scrollTop=0;
  }
  rail.replaceChildren(...tabs);grid.replaceChildren(...buttons);select(0);
  return key=>{const item=items.find(f=>f.key===key);if(item)select(groups.indexOf(item.group || '招牌'));};
}
