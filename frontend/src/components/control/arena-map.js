import {arenaFrame} from '../../api/media.js';

// Up is the forward axis confirmed by the operator.
export function setupArenaMap(root) {
  if (!root) return {sync(){}, destroy(){}};
  const field=root.querySelector('.arena-field'), bounds=root.querySelector('#arenaBounds');
  const marker=root.querySelector('#arenaMarker'), edge=root.querySelector('#arenaEdge');
  const label=root.querySelector('#arenaStatus'), size=root.querySelector('#arenaSize');
  const buffer=root.querySelector('#arenaBuffer'), site=root.querySelector('#arenaSite');
  let geometry, channel='', generation=0, timer, expiry, request;
  function state(next) {
    if (next===root.dataset.state) return;
    root.dataset.state=next;
    label.textContent={waiting:'等待定位',uncalibrated:'请先标定中心',live:'实时定位',buffer:'缓冲区',outside:'已在界外'}[next];
  }
  function clear(next='waiting') {
    clearTimeout(expiry);
    marker.setAttribute('hidden',''); edge.setAttribute('hidden',''); state(next);
  }
  function stop() {
    ++generation; channel=''; clearTimeout(timer); request?.abort(); clear();
  }
  function configure(area,openWalk) {
    const {width_m:w,depth_m:d,buffer_width_m:bw=w,buffer_depth_m:bd=d,site_width_m:sw=w,site_depth_m:sd=d}=area;
    if (![w,d,bw,bd,sw,sd].every(v=>Number.isFinite(v)&&v>0) || bw<w || bd<d || sw<bw || sd<bd) return false;
    const key=[w,d,bw,bd,sw,sd,openWalk].join('/');
    if (geometry?.key===key) return true;
    geometry={key,w,d,bw,bd,sw,sd,openWalk};
    for(const r of [bounds,buffer,site])r.style.display=openWalk?'none':'';
    field.setAttribute('viewBox',[-sw/2-.15,-sd/2-.15,sw+.30,sd+.30].join(' '));
    for (const [r,width,height] of [[bounds,w,d],[buffer,bw,bd],[site,sw,sd]])
      for (const [k,v] of Object.entries({x:-width/2,y:-height/2,width,height})) r.setAttribute(k,v);
    size.textContent=openWalk?'自由行走':w+' × '+d+' m';
    return true;
  }
  function render(p,elapsed) {
    clearTimeout(expiry);
    if (!p || ![p.forward_m,p.left_m,p.yaw_deg,p.ttl_ms].every(Number.isFinite)
        || p.ttl_ms<=elapsed || p.ttl_ms>1000 || Math.abs(p.yaw_deg)>180) {clear(); return;}
    const x=-p.left_m, y=-p.forward_m;
    const {w,d,bw,bd,sw,sd}=geometry;
    const offSite=Math.abs(x)>sw/2 || Math.abs(y)>sd/2;
    const outside=Math.abs(x)>bw/2 || Math.abs(y)>bd/2;
    const inBuffer=Math.abs(x)>w/2 || Math.abs(y)>d/2;
    if(geometry.openWalk) {
      // Follow measured odometry rather than clamping the robot to the old floor marks.
      field.setAttribute('viewBox',[x-sw/2-.15,y-sd/2-.15,sw+.3,sd+.3].join(' '));
      marker.removeAttribute('hidden');edge.setAttribute('hidden','');
      marker.setAttribute('transform',`translate(${x} ${y}) rotate(${-p.yaw_deg})`);
      state('live');expiry=setTimeout(clear,p.ttl_ms-elapsed);return;
    }
    marker.toggleAttribute('hidden',offSite);
    edge.toggleAttribute('hidden',!offSite);
    if (offSite) {
      // The chevron indicates the direction beyond the boundary, not a clamped robot position.
      const scale=Math.max(Math.abs(x)/(sw/2),Math.abs(y)/(sd/2));
      edge.setAttribute('transform',`translate(${x/scale} ${y/scale}) rotate(${Math.atan2(x,-y)*180/Math.PI})`);
    } else {
      marker.setAttribute('transform',`translate(${x} ${y}) rotate(${-p.yaw_deg})`);
    }
    state(outside?'outside':inBuffer?'buffer':'live');
    expiry=setTimeout(clear,p.ttl_ms-elapsed);
  }
  async function poll(session, ticket) {
    const controller=new AbortController(), start=performance.now();
    request=controller;
    const deadline=setTimeout(()=>controller.abort(),1100);
    try {
      const frame=await arenaFrame(session,controller.signal);
      if (ticket===generation) {
        if(frame?.session===session && !frame.pose && frame.needs_center)clear('uncalibrated');
        else render(frame?.session===session?frame.pose:null,performance.now()-start);
      }
    } catch {
      // A missed poll never extends the last measured pose; its own expiry still runs.
    } finally {
      clearTimeout(deadline);
      if (ticket===generation) {request=null;timer=setTimeout(()=>poll(session,ticket),270);}
    }
  }
  return {
    sync(s, connected) {
      const valid=s.play_area && configure(s.play_area,s.walking_mode==='open');
      const eligible=valid&&connected&&s.session&&!document.hidden&&['ready','waiting','starting'].includes(s.target_status);
      const next=eligible?[s.instance,s.mode,s.session,geometry.key].join(':'):'';
      if (next===channel) return;
      stop(); channel=next;
      if (next) poll(s.session,generation);
    },
    destroy:stop,
  };
}
