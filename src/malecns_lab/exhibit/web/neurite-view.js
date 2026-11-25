/* Draw only edges present in the selected body's traced SWC. Coordinates,
 * radii, and any annotated soma travel through one isotropic camera.
 * The automatic opening angle is a framing choice, not an anatomical axis. */
const cache=new WeakMap();
const clamp=(n,a,b)=>Math.max(a,Math.min(b,n));
const dot=(a,b)=>a[0]*b[0]+a[1]*b[1]+a[2]*b[2];
const unit=v=>{const m=Math.hypot(...v)||1;return v.map(x=>x/m);};
const cross=(a,b)=>[a[1]*b[2]-a[2]*b[1],a[2]*b[0]-a[0]*b[2],a[0]*b[1]-a[1]*b[0]];
const mix=(a,b,k)=>a.map((x,i)=>Math.round(x+(b[i]-x)*k));
const rgb=c=>'rgb('+c.join(',')+')';
const TAU=2*Math.PI;
export const restingPose=()=>({yaw:.20,pitch:-.18});
function axes(matrix){
  function component(forbid){
    let seed=[1,0,0],score=-1;
    for(const v of [[1,0,0],[0,1,0],[0,0,1]]){
      const k=forbid?dot(v,forbid):0;
      const p=unit(v.map((x,i)=>x-k*(forbid?.[i]||0)));
      const energy=dot(p,matrix.map(row=>dot(row,p)));
      if(energy>score){seed=p;score=energy;}
    }
    let v=seed;
    for(let j=0;j<18;j++){
      const w=matrix.map(row=>dot(row,v)),leak=forbid?dot(w,forbid):0;
      for(let k=0;k<3;k++)w[k]-=leak*(forbid?.[k]||0);
      if(Math.hypot(...w)<1e-10)break;v=unit(w);
    }
    return v;
  }
  const x=component(null);
  let y=component(x);
  if(Math.abs(dot(x,y))>.98)y=unit(cross(x,Math.abs(x[1])<.85?[0,1,0]:[0,0,1]));
  const z=unit(cross(x,y));y=unit(cross(z,x));
  return [x,y,z];
}
export function neuronGeometry(record){
  if(!record?.p||record.p.length<8||record.p.length%4)return null;
  if(cache.has(record))return cache.get(record);
  const p=record.p,n=p.length/4,mean=[0,0,0],cov=[[0,0,0],[0,0,0],[0,0,0]];
  const lo=[Infinity,Infinity,Infinity],hi=[-Infinity,-Infinity,-Infinity];
  for(let i=0;i<n;i++)for(let k=0;k<3;k++){const v=p[i*4+k];mean[k]+=v;lo[k]=Math.min(lo[k],v);hi[k]=Math.max(hi[k],v);}
  for(let k=0;k<3;k++)mean[k]/=n;
  const size=Math.max(1,...hi.map((v,k)=>v-lo[k]));
  for(let i=0;i<n;i++){
    const a=[0,1,2].map(k=>(p[4*i+k]-mean[k])/size);
    for(let d=0;d<3;d++)for(let k=0;k<3;k++)cov[d][k]+=a[d]*a[k];
  }
  const basis=axes(cov),xyz=new Float32Array(n*3),r=new Float32Array(n),edges=[];
  const soma=Number.isInteger(record.s)&&record.s>=0&&record.s<n?record.s:-1;
  if(soma!==-1){
    const a=[0,1,2].map(k=>p[soma*4+k]-mean[k]);
    if(dot(a,basis[0])>0){basis[0]=basis[0].map(x=>-x);basis[2]=basis[2].map(x=>-x);}
  }
  for(let i=0;i<n;i++){
    const a=[0,1,2].map(k=>(p[4*i+k]-mean[k])/size);
    for(let k=0;k<3;k++)xyz[3*i+k]=dot(a,basis[k]);
    // Do not guess a body at a root or invent axon/dendrite polarity.
    r[i]=record.r?.[i]>0?record.r[i]/size:0;
    const parent=p[4*i+3];if(parent>=0&&parent<n&&parent!==i)edges.push([parent,i]);
  }
  const model=edges.length?{n,xyz,r,edges,soma,screen:new Float32Array(n*4),roll:-.17+.15*basis[0][2],defaultExtent:null}:null;
  cache.set(record,model);return model;
}
function project(m,pose){
  const cy=Math.cos(pose.yaw),sy=Math.sin(pose.yaw),cp=Math.cos(pose.pitch),sp=Math.sin(pose.pitch);
  const cr=Math.cos(m.roll),sr=Math.sin(m.roll),v=m.xyz,s=m.screen;
  let l=Infinity,t=Infinity,r=-Infinity,b=-Infinity,lo=Infinity,hi=-Infinity;
  for(let i=0;i<m.n;i++){
    const j=i*3,k=i*4,a=v[j]*cy+v[j+2]*sy,d=-v[j]*sy+v[j+2]*cy,up=v[j+1]*cp-d*sp,z=v[j+1]*sp+d*cp;
    const mag=1/(1-.13*z),x=(a*cr-up*sr)*mag,y=-(a*sr+up*cr)*mag,rad=m.r[i]*mag;
    s[k]=x;s[k+1]=y;s[k+2]=z;s[k+3]=rad;
    l=Math.min(l,x-rad);r=Math.max(r,x+rad);t=Math.min(t,y-rad);b=Math.max(b,y+rad);lo=Math.min(lo,z);hi=Math.max(hi,z);
  }
  return {l,t,r,b,lo,hi};
}
function somaBody(g,x,y,rad,ink){
  const f=g.createRadialGradient(x-rad*.31,y-rad*.32,rad*.07,x,y,rad);
  f.addColorStop(0,rgb(mix(ink,[250,247,255],.85)));f.addColorStop(.33,rgb(mix(ink,[235,210,255],.42)));
  f.addColorStop(.80,rgb(mix(ink,[44,52,99],.56)));f.addColorStop(1,rgb(ink));
  g.fillStyle=f;g.beginPath();g.arc(x,y,rad,0,TAU);g.fill();
}
function somaTag(g,x,y,rad,box,ink){
  const right=x-box.x<box.w*.55,dx=right?1:-1,dy=y-box.y<box.h*.48?1:-1;
  const X=clamp(x+dx*(rad+25),box.x+26,box.x+box.w-26),Y=clamp(y+dy*(rad+22),box.y+12,box.y+box.h-12);
  g.lineWidth=.85;g.strokeStyle=rgb(mix(ink,[115,140,174],.60));g.beginPath();g.moveTo(x+dx*rad*.74,y+dy*rad*.74);g.lineTo(X,Y);g.stroke();
  g.font='500 12px system-ui,sans-serif';g.textAlign='center';g.textBaseline='middle';
  g.fillStyle='#0b182bee';g.fillRect(X-16,Y-8,32,16);g.fillStyle='#dbe8fa';g.fillText('胞体',X,Y);
}
// A projected conical strip with rounded section ends. The two end radii
// remain independent: a thick branch tapering into a twig is not a capsule
// with the pair's mean width. Several lit strips suggest a cylindrical wall.
function strip(path,s,a,b,nx,ny,ra,rb,left,right){
  const ax=s[a],ay=s[a+1],bx=s[b],by=s[b+1],mid=(left+right)*.5,half=(right-left)*.5;
  if((bx-ax)*ny-(by-ay)*nx<0)[left,right]=[right,left];
  path.moveTo(ax+nx*ra*left,ay+ny*ra*left);path.lineTo(bx+nx*rb*left,by+ny*rb*left);
  path.lineTo(bx+nx*rb*right,by+ny*rb*right);path.lineTo(ax+nx*ra*right,ay+ny*ra*right);path.closePath();
  for(const [x,y,r] of [[ax,ay,ra],[bx,by,rb]]){
    const X=x+nx*r*mid,Y=y+ny*r*mid,R=r*half;
    path.moveTo(X+R,Y);path.arc(X,Y,R,0,TAU);
  }
}
/** No animation clock; the caller redraws after a drag, resize or data load. */
export function drawNeuron(g,m,box,pose,tint,small=false,turning=false){
  if(!m||box.w<3||box.h<3)return false;
  if(!m.defaultExtent)m.defaultExtent=project(m,restingPose());
  const d=project(m,pose),home=m.defaultExtent;
  const fit=e=>Math.min(box.w/Math.max(.08,e.r-e.l),box.h/Math.max(.08,e.b-e.t));
  const k=Math.min(fit(d),fit(home)*1.05)*(small?.91:.94);
  const ox=box.x+box.w/2-(d.r+d.l)*k/2,oy=box.y+box.h/2-(d.t+d.b)*k/2,s=m.screen;
  for(let i=0;i<m.n;i++){const j=i*4;s[j]=ox+s[j]*k;s[j+1]=oy+s[j+1]*k;s[j+3]*=k;}
  const bins=small?3:7,levels=small?3:8,total=bins*levels,paths=new Array(total);
  // Keep every true parent/child edge in motion. For dense cells the cheaper
  // tube shading frees the main thread; the tapered section returns at rest.
  const sides=small||(turning&&m.edges.length>320)?null:Array.from({length:bins},()=>[new Path2D(),new Path2D(),new Path2D()]);
  const limit=small?2.6:Math.max(3,Math.min(box.w,box.h)*.087);
  const base=small?.68:.93;
  // Near/far sorting + a lit core gives tubes depth. Radius bins only affect
  // display weight; the neuron centreline is always the recorded polyline.
  const widths=Array.from({length:levels},(_,i)=>base*Math.pow(limit*2/base,i/(levels-1)));
  const depthSpan=Math.max(d.hi-d.lo,.12);
  for(const [parent,child] of m.edges){
    const a=parent*4,b=child*4;
    const depth=clamp(Math.floor((.5*(s[a+2]+s[b+2])-d.lo)/depthSpan*bins),0,bins-1);
    const diameter=clamp(s[a+3]+s[b+3],base,limit*2);
    const level=clamp(Math.round(Math.log(diameter/base)/Math.log(limit*2/base)*(levels-1)),0,levels-1);
    const i=depth*levels+level,path=paths[i]??(paths[i]=new Path2D());
    path.moveTo(s[a],s[a+1]);path.lineTo(s[b],s[b+1]);
    if(sides){
      const dx=s[b]-s[a],dy=s[b+1]-s[a+1],len=Math.hypot(dx,dy);
      let nx=len?-dy/len:1,ny=len?dx/len:0;if(nx*.7+ny*.72>0){nx=-nx;ny=-ny;}
      const ra=clamp(s[a+3],base*.52,limit),rb=clamp(s[b+3],base*.52,limit);
      strip(sides[depth][0],s,a,b,nx,ny,ra,rb,-1,1);
      strip(sides[depth][1],s,a,b,nx,ny,ra,rb,-.57,.85);
      if(Math.max(ra,rb)>.75)strip(sides[depth][2],s,a,b,nx,ny,ra,rb,.10,.46);
    }
  }
  g.save();g.beginPath();g.rect(box.x,box.y,box.w,box.h);g.clip();
  g.lineCap='round';g.lineJoin='round';
  const inkFar=mix(tint,[116,115,206],.65),inkNear=mix(tint,[228,221,255],.38);
  if(!small){
    // Subtle optical bloom on existing segments only (no synthetic branches).
    g.strokeStyle='rgba(137,159,249,.075)';
    for(let i=0;i<total;i++)if(paths[i]){g.lineWidth=widths[i%levels]+4;g.stroke(paths[i]);}
  }
  for(let depth=0;depth<bins;depth++){
    const z=depth/(bins-1),tone=mix(inkFar,inkNear,.13+.85*z);
    if(sides){
      const paint=[mix(tone,[32,48,85],.57-.16*z),mix(tone,[194,204,251],.11+.26*z),mix(tone,[246,241,255],.46+.24*z)];
      sides[depth].forEach((path,i)=>{g.fillStyle=rgb(paint[i]);g.fill(path);});
      continue;
    }
    for(let level=0;level<levels;level++){
      const path=paths[depth*levels+level];if(!path)continue;
      const w=widths[level];g.lineWidth=w;g.strokeStyle=rgb(mix(tone,[19,39,69],(w>2.5?.57:.29)-.16*z));g.stroke(path);
      if(w>=1.4||!small){
        g.lineWidth=Math.max(small?.52:.63,w*.63);g.strokeStyle=rgb(mix(tone,[236,242,254],.08+.23*z));g.stroke(path);
      }
      if(!small&&w>3.5){g.lineWidth=Math.max(.65,w*.14);g.strokeStyle=rgb(mix(tone,[245,245,255],.59));g.stroke(path);}
    }
  }
  if(m.soma!==-1){
    const j=m.soma*4,rad=clamp(s[j+3],small?1.1:2.4,limit);
    somaBody(g,s[j],s[j+1],rad,tint);
    if(!small&&box.w>150&&box.h>94)somaTag(g,s[j],s[j+1],rad,box,tint);
  }
  g.restore();return true;
}
