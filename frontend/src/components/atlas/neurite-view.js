import { t } from '../../shared/locale.js';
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
  // Frame once in specimen space. An asymmetric arbor must not slide as its
  // silhouette changes. Include every branch and its radius in the orbit.
  const low=[Infinity,Infinity,Infinity],high=[-Infinity,-Infinity,-Infinity];
  for(let i=0;i<n;i++)for(let k=0;k<3;k++){
    const v=xyz[3*i+k];low[k]=Math.min(low[k],v-r[i]);high[k]=Math.max(high[k],v+r[i]);
  }
  const pivot=low.map((v,k)=>(v+high[k])*.5);let radius=.001;
  for(let i=0;i<n;i++){
    const j=3*i;for(let k=0;k<3;k++)xyz[j+k]-=pivot[k];
    radius=Math.max(radius,Math.hypot(xyz[j],xyz[j+1],xyz[j+2])+r[i]);
  }
  const model=edges.length?{n,xyz,r,edges,soma,radius,screen:new Float32Array(n*4),roll:-.17+.15*basis[0][2],defaultExtent:null}:null;
  cache.set(record,model);return model;
}
function project(m,pose){
  const cy=Math.cos(pose.yaw),sy=Math.sin(pose.yaw),cp=Math.cos(pose.pitch),sp=Math.sin(pose.pitch);
  const cr=Math.cos(m.roll),sr=Math.sin(m.roll),v=m.xyz,s=m.screen;
  let l=Infinity,t=Infinity,r=-Infinity,b=-Infinity,lo=Infinity,hi=-Infinity;
  for(let i=0;i<m.n;i++){
    const j=i*3,k=i*4,a=v[j]*cy+v[j+2]*sy,d=-v[j]*sy+v[j+2]*cy,up=v[j+1]*cp-d*sp,z=v[j+1]*sp+d*cp;
    const x=a*cr-up*sr,y=-(a*sr+up*cr),rad=m.r[i];
    s[k]=x;s[k+1]=y;s[k+2]=z;s[k+3]=rad;
    l=Math.min(l,x-rad);r=Math.max(r,x+rad);t=Math.min(t,y-rad);b=Math.max(b,y+rad);lo=Math.min(lo,z);hi=Math.max(hi,z);
  }
  return {l,t,r,b,lo,hi};
}
function somaBody(g,x,y,rad,ink){
  const f=g.createRadialGradient(x-rad*.31,y-rad*.32,rad*.07,x,y,rad);
  f.addColorStop(0,rgb(mix(ink,[247,253,252],.85)));f.addColorStop(.33,rgb(mix(ink,[223,240,236],.42)));
  f.addColorStop(.80,rgb(mix(ink,[45,75,66],.56)));f.addColorStop(1,rgb(ink));
  g.fillStyle=f;g.beginPath();g.arc(x,y,rad,0,TAU);g.fill();
}
function somaTag(g,x,y,rad,box,ink){
  if(x<box.x||x>box.x+box.w||y<box.y||y>box.y+box.h)return;
  const X=clamp(x+rad+25,box.x+20,box.x+box.w-20),Y=clamp(y-rad-22,box.y+12,box.y+box.h-12);
  const dx=X-x,dy=Y-y,len=Math.hypot(dx,dy)||1;
  g.lineWidth=.85;g.strokeStyle=rgb(mix(ink,[132,163,168],.60));g.beginPath();g.moveTo(x+dx*rad/len,y+dy*rad/len);g.lineTo(X,Y);g.stroke();
  g.font='500 12px system-ui,sans-serif';g.textAlign='center';g.textBaseline='middle';
  g.fillStyle='#0b131aee';g.fillRect(X-17,Y-9,34,18);g.strokeStyle='#43565d';g.strokeRect(X-17,Y-9,34,18);
  g.fillStyle='#edf6f5';g.fillText(t('胞体'),X,Y);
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
function framing(m,box,small=false){
  let k=Math.min(box.w,box.h)*.47/m.radius,ox=box.x+box.w/2,oy=box.y+box.h/2;
  if(small){ // Fixed-angle portraits can fill their small circular inset.
    const h=m.defaultExtent??=project(m,restingPose());
    k=.91*Math.min(box.w/Math.max(.08,h.r-h.l),box.h/Math.max(.08,h.b-h.t));
    ox-=(h.r+h.l)*k/2;oy-=(h.t+h.b)*k/2;
  }
  return {k,ox,oy};
}
// The CPU fallback and the depth-tested detail view share a rigid camera.
export function drawNeuron(g,m,box,pose,tint,small=false){
  if(!m||box.w<3||box.h<3)return false;
  const {k,ox,oy}=framing(m,box,small),s=m.screen;project(m,pose);
  for(let i=0;i<m.n;i++){const j=i*4;s[j]=ox+s[j]*k;s[j+1]=oy+s[j+1]*k;s[j+3]*=k;}
  const bins=small?3:7,levels=small?3:8,total=bins*levels,paths=new Array(total);
  // Choose one representation per specimen, never a different one on pointer-up.
  const sides=small||m.edges.length>320?null:Array.from({length:bins},()=>[new Path2D(),new Path2D(),new Path2D()]);
  const limit=small?2.6:Math.max(3,Math.min(box.w,box.h)*.087);
  const base=small?.68:.93;
  // Near/far sorting + a lit core gives tubes depth. Radius bins only affect
  // display weight; the neuron centreline is always the recorded polyline.
  const widths=Array.from({length:levels},(_,i)=>base*Math.pow(limit*2/base,i/(levels-1)));
  const depthSpan=2*m.radius;
  for(const [parent,child] of m.edges){
    const a=parent*4,b=child*4;
    const depth=clamp(Math.floor((.5*(s[a+2]+s[b+2])+m.radius)/depthSpan*bins),0,bins-1);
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
  const inkFar=mix(tint,[99,151,138],.65),inkNear=mix(tint,[226,241,243],.38);
  if(!small){
    // Subtle optical bloom on existing segments only (no synthetic branches).
    g.strokeStyle='rgba(151,200,173,.075)';
    for(let i=0;i<total;i++)if(paths[i]){g.lineWidth=widths[i%levels]+4;g.stroke(paths[i]);}
  }
  for(let depth=0;depth<bins;depth++){
    const z=depth/(bins-1),tone=mix(inkFar,inkNear,.13+.85*z);
    if(sides){
      const paint=[mix(tone,[34,62,52],.57-.16*z),mix(tone,[198,223,198],.11+.26*z),mix(tone,[242,250,251],.46+.24*z)];
      sides[depth].forEach((path,i)=>{g.fillStyle=rgb(paint[i]);g.fill(path);});
      continue;
    }
    for(let level=0;level<levels;level++){
      const path=paths[depth*levels+level];if(!path)continue;
      const w=widths[level];g.lineWidth=w;g.strokeStyle=rgb(mix(tone,[30,54,45],(w>2.5?.57:.29)-.16*z));g.stroke(path);
      if(w>=1.4||!small){
        g.lineWidth=Math.max(small?.52:.63,w*.63);g.strokeStyle=rgb(mix(tone,[234,246,247],.08+.23*z));g.stroke(path);
      }
      if(!small&&w>3.5){g.lineWidth=Math.max(.65,w*.14);g.strokeStyle=rgb(mix(tone,[244,249,250],.59));g.stroke(path);}
    }
  }
  if(m.soma!==-1){
    const j=m.soma*4,rad=clamp(s[j+3],small?1.1:2.4,limit);
    somaBody(g,s[j],s[j+1],rad,tint);
    if(!small&&box.w>150&&box.h>94)somaTag(g,s[j],s[j+1],rad,box,tint);
  }
  g.restore();return true;
}

// Straight tube sections follow the actual SWC parent index. Round joints sit at
// the very same 3-D endpoints. Build once; during orbit only the camera changes.
function tubeBatches(m,upload){
  const sides=8,rings=3,ring=Array.from({length:sides},(_,i)=>[Math.cos(i*TAU/sides),Math.sin(i*TAU/sides)]);
  const joins=[[0,0,-1]],faces=[];
  for(let j=1;j<=rings;j++){
    const a=Math.PI*j/(rings+1);
    for(const [c,s] of ring)joins.push([c*Math.sin(a),s*Math.sin(a),-Math.cos(a)]);
  }
  const top=joins.push([0,0,1])-1;
  for(let i=0;i<sides;i++){
    const j=(i+1)%sides;faces.push(0,i+1,j+1);
    for(let k=0;k<rings-1;k++){const a=1+k*sides;faces.push(a+i,a+sides+i,a+j,a+j,a+sides+i,a+sides+j);}
    faces.push(top,top-sides+j,top-sides+i);
  }
  const parent=new Int32Array(m.n).fill(-1);for(const [a,b] of m.edges)parent[b]=a;
  // Per-batch uint16 indices also work on WebGL 1 without optional extensions.
  let verts=[],indices=[];
  const vertex=(id,n,soma)=>{const j=id*3;verts.push(m.xyz[j],m.xyz[j+1],m.xyz[j+2],...n,m.r[id],soma?1:0);};
  for(let b=0;b<m.n;b++){
    if(verts.length/8+joins.length+2*sides>65535){upload(verts,indices);verts=[];indices=[];}
    let first=verts.length/8;
    for(const normal of joins)vertex(b,normal,b===m.soma);
    for(const i of faces)indices.push(first+i);
    const a=parent[b];if(a<0)continue;
    const axis=[0,1,2].map(k=>m.xyz[3*b+k]-m.xyz[3*a+k]);if(Math.hypot(...axis)<1e-8)continue;
    const dir=unit(axis),u=unit(cross(dir,Math.abs(dir[2])<.85?[0,0,1]:[0,1,0])),v=cross(dir,u);
    first=verts.length/8;
    for(const id of [a,b])for(const [c,s] of ring)vertex(id,u.map((n,k)=>n*c+v[k]*s),false);
    for(let i=0;i<sides;i++){
      const j=(i+1)%sides,l=first+i,h=first+j;
      indices.push(l,l+sides,h,h,l+sides,h+sides);
    }
  }
  if(indices.length)upload(verts,indices);
}
const tubeVertex=`
attribute vec3 point,normal;
attribute vec2 radiusMark;
uniform vec4 angle; uniform vec2 roll,viewport,center;
uniform float pxScale,depthScale,cap;
varying mediump vec3 N; varying mediump float soma;
vec3 rotatePoint(vec3 p){
  float a=p.x*angle.x+p.z*angle.y,d=-p.x*angle.y+p.z*angle.x,up=p.y*angle.z-d*angle.w;
  return vec3(a*roll.x-up*roll.y,a*roll.y+up*roll.x,p.y*angle.w+d*angle.z);
}
void main(){
  N=rotatePoint(normal);soma=radiusMark.y;
  float rad=clamp(radiusMark.x*pxScale,mix(.68,2.4,soma),cap);
  vec3 p=rotatePoint(point)+N*(rad/pxScale);
  vec2 px=center+vec2(p.x,-p.y)*pxScale;
  gl_Position=vec4(px.x*2./viewport.x-1.,1.-px.y*2./viewport.y,-p.z*depthScale,1.);
}`;
const tubeFragment=`
precision mediump float;
uniform vec3 ink;
varying mediump vec3 N; varying mediump float soma;
void main(){
  vec3 n=normalize(N),lamp=normalize(vec3(-.46,.68,.63));
  float diffuse=max(0.,dot(n,lamp)),shine=pow(max(0.,dot(n,normalize(lamp+vec3(0,0,1)))),14.);
  vec3 rgb=ink*(.46+.46*diffuse)+vec3(.08,.12,.14)*diffuse+(.17+.16*soma)*shine;
  gl_FragColor=vec4(rgb,1.);
}`;
export function createArborSurface(m,redraw){
  const canvas=document.createElement('canvas');canvas.className='lens-arbor';canvas.setAttribute('aria-hidden','true');
  let gl;try{gl=canvas.getContext('webgl',{alpha:true,antialias:true,depth:true,premultipliedAlpha:true});}catch{return null;}
  if(!gl)return null;
  const program=gl.createProgram(),shaders=[],batches=[],buffers=[];
  const lost=()=>redraw();
  function destroy(){
    canvas.removeEventListener('webglcontextlost',lost);canvas.remove();
    for(const b of buffers)gl.deleteBuffer(b);for(const s of shaders)gl.deleteShader(s);gl.deleteProgram(program);
    gl.getExtension('WEBGL_lose_context')?.loseContext();
  }
  try{
    for(const [kind,src] of [[gl.VERTEX_SHADER,tubeVertex],[gl.FRAGMENT_SHADER,tubeFragment]]){
      const s=gl.createShader(kind);shaders.push(s);gl.shaderSource(s,src);gl.compileShader(s);gl.attachShader(program,s);
    }
    gl.linkProgram(program);if(!gl.getProgramParameter(program,gl.LINK_STATUS)){destroy();return null;}
    gl.useProgram(program);gl.enable(gl.DEPTH_TEST);gl.depthFunc(gl.LEQUAL);gl.clearColor(0,0,0,0);
    const attrib=['point','normal','radiusMark'].map(k=>gl.getAttribLocation(program,k));
    const u=Object.fromEntries(['angle','roll','viewport','center','pxScale','depthScale','cap','ink'].map(k=>[k,gl.getUniformLocation(program,k)]));
    const buffer=(kind,data)=>{const b=gl.createBuffer();buffers.push(b);gl.bindBuffer(kind,b);gl.bufferData(kind,data,gl.STATIC_DRAW);return b;};
    tubeBatches(m,(v,i)=>batches.push([buffer(gl.ARRAY_BUFFER,new Float32Array(v)),buffer(gl.ELEMENT_ARRAY_BUFFER,new Uint16Array(i)),i.length]));
    for(const loc of attrib)gl.enableVertexAttribArray(loc);canvas.addEventListener('webglcontextlost',lost);
    return {canvas,destroy,draw(g,box,pose,tint,area,dpr){
      if(gl.isContextLost())return false;
      const w=Math.max(1,Math.round(area.w*dpr)),h=Math.max(1,Math.round(area.h*dpr));
      if(canvas.width!==w||canvas.height!==h){canvas.width=w;canvas.height=h;}
      canvas.style.width=area.w+'px';canvas.style.height=area.h+'px';
      const {k,ox,oy}=framing(m,box),cy=Math.cos(pose.yaw),sy=Math.sin(pose.yaw),cp=Math.cos(pose.pitch),sp=Math.sin(pose.pitch);
      const cr=Math.cos(m.roll),sr=Math.sin(m.roll),cap=Math.max(3,Math.min(box.w,box.h)*.087);
      gl.viewport(0,0,w,h);gl.clear(gl.COLOR_BUFFER_BIT|gl.DEPTH_BUFFER_BIT);
      gl.uniform4f(u.angle,cy,sy,cp,sp);gl.uniform2f(u.roll,cr,sr);gl.uniform2f(u.viewport,area.w,area.h);gl.uniform2f(u.center,ox,oy);
      gl.uniform1f(u.pxScale,k);gl.uniform1f(u.depthScale,.86/(m.radius+3/k));gl.uniform1f(u.cap,cap);
      gl.uniform3fv(u.ink,tint.map(t=>(.24+.76*t/255)));
      for(const [v,i,count] of batches){
        gl.bindBuffer(gl.ARRAY_BUFFER,v);gl.bindBuffer(gl.ELEMENT_ARRAY_BUFFER,i);
        attrib.forEach((loc,j)=>gl.vertexAttribPointer(loc,j===2?2:3,gl.FLOAT,false,32,j*12));
        gl.drawElements(gl.TRIANGLES,count,gl.UNSIGNED_SHORT,0);
      }
      if(m.soma>=0&&area.w>150&&area.h>94){
        const j=m.soma*3,x=m.xyz[j],y=m.xyz[j+1],z=m.xyz[j+2],a=x*cy+z*sy,d=-x*sy+z*cy,up=y*cp-d*sp;
        somaTag(g,ox+(a*cr-up*sr)*k,oy-(a*sr+up*cr)*k,clamp(m.r[m.soma]*k,2.4,cap),area,tint);
      }
      return true;
    }};
  }catch{destroy();return null;}
}
