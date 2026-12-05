import { createCategoryRail } from './category-rail.js';
// The visual library follows the same category rail as movements. Changing a group
// only browses posters: it never plays a film or acquires robot control.
import {registerFaceLabels} from '../../shared/locale-copy.js';

export function mountFaceShelf(items, choose) {
  const rail=document.getElementById('faceGroups'), grid=document.getElementById('faceActions');
  registerFaceLabels(items);
  const groups=[...new Set(items.map(item=>item.group || '招牌'))];
  const {tabs, select:markSelected, nextIndex}=createCategoryRail(rail,grid,groups,'face-group-');
  tabs.forEach((b,i)=>{
    b.onclick=()=>select(i);
    b.onkeydown=e=>{
      const next=nextIndex(i,e.key);
      if(next!==undefined){e.preventDefault();select(next);tabs[next].focus();}
    };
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
    markSelected(i);
    buttons.forEach((b,j)=>{b.hidden=(items[j].group || '招牌')!==groups[i];});
    grid.scrollTop=0;
  }
  grid.replaceChildren(...buttons);select(0);
  return key=>{const item=items.find(f=>f.key===key);if(item)select(groups.indexOf(item.group || '招牌'));};
}
