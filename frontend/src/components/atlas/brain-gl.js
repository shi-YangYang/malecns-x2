/* Registered MaleCNS major-compartment surfaces. Both renderers and the hit test
 * share the same specimen coordinates, camera and four selectable regions. */
const INK={central:[.50,.74,.88],left:[.16,.86,.68],right:[.4,.70,.99],neck:[.53,.66,.63],vnc:[.29,.57,.76]};
// Cool, steady anatomical light. Yellow-green and amber remain exclusive to measured activity.
const PHOSPHOR={central:[.66,.90,.98],left:[.29,.94,.78],right:[.50,.79,1],vnc:[.37,.82,1]};
const keys=['central','left','right','neck','vnc'];
export function projectXYZ(x,y,z,v,out,offset=0){
  const side=x*v.cy+z*v.sy,depth=-x*v.sy+z*v.cy,up=y*v.cp-depth*v.sp,front=y*v.sp+depth*v.cp;
  const scale=v.scale/(1-.14*front);
  out[offset]=v.centerX+side*scale;out[offset+1]=v.centerY-up*scale;out[offset+2]=front;return out;
}
export function project(p,v,out){return projectXYZ(p[0],p[1],p[2],v,out);}
export function specimen(shells){
  const lo=[Infinity,Infinity,Infinity],hi=lo.map(()=>-Infinity);
  for(const k of keys){
    const s=shells[k];if(!s?.v.length||!s.f.length||!s.low?.f.length)throw Error('中枢轮廓不完整');
    for(let i=0;i<s.v.length;i++){const a=i%3;lo[a]=Math.min(lo[a],s.v[i]);hi[a]=Math.max(hi[a],s.v[i]);}
  }
  const mid=lo.map((x,i)=>(x+hi[i])/2),extent=Math.max(...hi.map((x,i)=>x-lo[i]))/2;
  // One isotropic transform for the whole specimen, including somata and live body IDs.
  const position=(x,y,z)=>[(mid[0]-x)/extent,(mid[1]-y)/extent,(z-mid[2])/extent];
  function mesh(k,source){
    const v=new Float32Array(source.v.length),f=Uint16Array.from(source.f),n=new Float32Array(v.length),center=[0,0,0];
    if(v.length%3||f.length%3||v.length/3>65535||source.f.some(i=>!Number.isInteger(i)||i<0||3*i>=v.length))throw Error('中枢网格格式不符');
    for(let j=0;j<v.length;j+=3){v.set(position(...source.v.slice(j,j+3)),j);for(let a=0;a<3;a++)center[a]+=v[j+a];}
    for(let a=0;a<3;a++)center[a]/=v.length/3;
    let volume=0;
    for(let j=0;j<f.length;j+=3){
      const a=f[j]*3,b=f[j+1]*3,c=f[j+2]*3;
      const ux=v[b]-v[a],uy=v[b+1]-v[a+1],uz=v[b+2]-v[a+2],vx=v[c]-v[a],vy=v[c+1]-v[a+1],vz=v[c+2]-v[a+2];
      const x=uy*vz-uz*vy,y=uz*vx-ux*vz,z=ux*vy-uy*vx;
      for(const i of [a,b,c]){n[i]+=x;n[i+1]+=y;n[i+2]+=z;}
      volume+=(v[a]-center[0])*x+(v[a+1]-center[1])*y+(v[a+2]-center[2])*z;
    }
    const sign=volume<0?-1:1;
    for(let i=0;i<n.length;i+=3){const l=sign/(Math.hypot(n[i],n[i+1],n[i+2])||1);n[i]*=l;n[i+1]*=l;n[i+2]*=l;}
    if(sign<0)for(let i=0;i<f.length;i+=3){const b=f[i+1];f[i+1]=f[i+2];f[i+2]=b;}
    return {key:k,v,n,f,center,ink:INK[k]};
  }
  const interior=k=>shells[k].neuropil??shells[k];
  const detailed=keys.map(k=>mesh(k,interior(k))),coarse=keys.map(k=>mesh(k,interior(k).low));
  const tissue=keys.filter(k=>shells[k].neuropil).map(k=>mesh(k,shells[k]));
  const tissueLow=keys.filter(k=>shells[k].neuropil).map(k=>mesh(k,shells[k].low));
  const neck=detailed.find(m=>m.key==='neck').v;
  let headEnd=Infinity,cordEnd=-Infinity;
  for(let i=2;i<neck.length;i+=3){headEnd=Math.min(headEnd,neck[i]);cordEnd=Math.max(cordEnd,neck[i]);}
  const junction={central:headEnd,vnc:cordEnd};
  return {position,detailed,coarse,tissue,tissueLow,junction,centers:Object.fromEntries(detailed.map(m=>[m.key,m.center]))};
}
function projectMesh(m,view){
  const p=m.screen??=new Float32Array(m.v.length);
  for(let i=0;i<p.length;i+=3)projectXYZ(m.v[i],m.v[i+1],m.v[i+2],view,p,i);
  return p;
}
// Depth-aware triangle picking, only when a visitor taps. Background is not selectable.
export function pickShell(model,view,x,y){
  let front=-Infinity,hit=null;
  for(const m of [...model.detailed,...model.tissueLow]){
    const p=projectMesh(m,view),f=m.f;
    for(let i=0;i<f.length;i+=3){
      const a=f[i]*3,b=f[i+1]*3,c=f[i+2]*3,ax=p[a],ay=p[a+1];
      if(x<Math.min(ax,p[b],p[c])||x>Math.max(ax,p[b],p[c])||y<Math.min(ay,p[b+1],p[c+1])||y>Math.max(ay,p[b+1],p[c+1]))continue;
      const ux=p[b]-ax,uy=p[b+1]-ay,vx=p[c]-ax,vy=p[c+1]-ay,det=ux*vy-uy*vx;
      if(Math.abs(det)<.001)continue;
      const u=((x-ax)*vy-(y-ay)*vx)/det,v=(ux*(y-ay)-uy*(x-ax))/det;
      if(u<0||v<0||u+v>1)continue;
      const z=p[a+2]+u*(p[b+2]-p[a+2])+v*(p[c+2]-p[a+2]);
      if(z>front){front=z;hit=m.key;}
    }
  }
  return hit==='neck'?null:hit;
}

const VERTEX=`
attribute vec3 pos, norm;
attribute float caliber;
uniform lowp int layerPass;
uniform float pointScale;
varying mediump float depthLight,mark;
uniform vec4 camera;
uniform vec4 lens;
varying vec3 N;
varying float specimenZ;
vec3 rotate(vec3 p){
 float z=-p.x*camera.y+p.z*camera.x;
 return vec3(p.x*camera.x+p.z*camera.y,p.y*camera.z-z*camera.w,p.y*camera.w+z*camera.z);
}
void main(){
 vec3 p=rotate(pos);N=rotate(norm);specimenZ=pos.z;float q=1.-.14*p.z;
 gl_Position=vec4(p.xy*lens.xy+lens.zw*q,-.5*p.z,q);
 depthLight=clamp(.74+.40*p.z,.32,1.);mark=caliber;
 gl_PointSize=(layerPass==3?26.:6.3+5.0*caliber)*pointScale/q;
}`;
const FRAGMENT=`
precision mediump float;
uniform vec3 pigment;
uniform bool veil;
uniform float stalk;
uniform lowp int layerPass;  // 0 shell, 1 SWC fiber, 2 anchored bead, 3 bead halo
varying mediump float depthLight,mark;
uniform float joint;
varying vec3 N;
varying float specimenZ;
void main(){
 if(layerPass!=0){
   vec3 color=pigment;float alpha;
   if(layerPass==1){
     color=mix(pigment,vec3(.84,.98,1.),.32);alpha=.28+.48*depthLight;
   }else{
     float r=length(2.*gl_PointCoord-1.);if(r>=1.)discard;
     float soft=max(0.,1.-r*r),core=1.-smoothstep(.08,.36,r);
     alpha=layerPass==3?.14*soft*soft*soft*depthLight:
         (.28*pow(soft,4.)+.88*core)*(.55+.45*mark)*depthLight;
     if(layerPass==2)color=mix(pigment,vec3(.94,1.,1.),.64*core);
   }
   alpha=min(alpha,1.);gl_FragColor=vec4(color*alpha,alpha);return;
 }
 vec3 n=normalize(N);if(n.z<0.)n=-n;
 vec3 key=normalize(vec3(-.57,.72,.59));
 float lamp=max(0.,dot(n,key)),side=max(0.,dot(n,normalize(vec3(.68,-.16,.70))));
 float rim=pow(1.-clamp(n.z,0.,1.),1.4);
 float shine=pow(max(0.,dot(n,normalize(key+vec3(0.,0.,1.)))),30.);
 vec3 c=pigment*(.19+.52*lamp+.1*side);
 c+=rim*(.69*pigment+vec3(.12,.21,.23))+.11*shine;
 // The neck has tissue coverage but no through-going sampled arbor. Light its
 // actual ridges so the head remains visibly joined to the cord without fake fibers.
 c+=stalk*pigment*(.15+.20*lamp+.27*sqrt(rim));
 if(veil){
   // Give the true tissue at either end of the neck enough contrast to remain legible.
   float collar=1.-smoothstep(.025,.21,abs(specimenZ-joint));
   float a=.055+.39*rim+.40*collar;vec3 skin=mix(c,vec3(.52,.76,.79),.56-.20*collar);
   gl_FragColor=vec4(skin*a,a);
 }else{gl_FragColor=vec4(c,1.);}
}`;
export function createBrainLayer(canvas,model){
  let gl;try{gl=canvas.getContext('webgl',{alpha:true,antialias:true,depth:true,premultipliedAlpha:true});}catch{return null;}
  if(!gl)return null;
  const buffers=[],shaders=[],program=gl.createProgram();
  function destroy(){for(const b of buffers)gl.deleteBuffer(b);for(const s of shaders)gl.deleteShader(s);gl.deleteProgram(program);}
  function buffer(target,data){const b=gl.createBuffer();buffers.push(b);gl.bindBuffer(target,b);gl.bufferData(target,data,gl.STATIC_DRAW);return b;}
  try{
    for(const [type,code] of [[gl.VERTEX_SHADER,VERTEX],[gl.FRAGMENT_SHADER,FRAGMENT]]){
      const s=gl.createShader(type);shaders.push(s);gl.shaderSource(s,code);gl.compileShader(s);gl.attachShader(program,s);
    }
    gl.linkProgram(program);if(!gl.getProgramParameter(program,gl.LINK_STATUS))throw Error('shell shader');
    gl.useProgram(program);
    const pos=gl.getAttribLocation(program,'pos'),norm=gl.getAttribLocation(program,'norm');
    const camera=gl.getUniformLocation(program,'camera'),lens=gl.getUniformLocation(program,'lens'),ink=gl.getUniformLocation(program,'pigment');
    const veil=gl.getUniformLocation(program,'veil'),joint=gl.getUniformLocation(program,'joint');
    const stalk=gl.getUniformLocation(program,'stalk'),pass=gl.getUniformLocation(program,'layerPass'),pointScale=gl.getUniformLocation(program,'pointScale');
    const size=gl.getAttribLocation(program,'caliber');
    const light=model.light.map(b=>({ink:PHOSPHOR[b.key],dots:buffer(gl.ARRAY_BUFFER,b.dots),points:b.dots.length/4,
      fibers:buffer(gl.ARRAY_BUFFER,b.lines),lineCount:b.lines.length/3}));
    const ready=[...model.detailed,...model.tissue].map(m=>({p:buffer(gl.ARRAY_BUFFER,m.v),n:buffer(gl.ARRAY_BUFFER,m.n),f:buffer(gl.ELEMENT_ARRAY_BUFFER,m.f),count:m.f.length,ink:m.ink,stalk:m.key==='neck'?1:0,joint:model.junction[m.key]??9}));
    gl.enableVertexAttribArray(pos);gl.enableVertexAttribArray(norm);gl.enable(gl.DEPTH_TEST);gl.clearColor(0,0,0,0);
    return {draw(v){
      if(gl.isContextLost())return false;
      gl.viewport(0,0,canvas.width,canvas.height);gl.clear(gl.COLOR_BUFFER_BIT|gl.DEPTH_BUFFER_BIT);
      gl.uniform4f(camera,v.cy,v.sy,v.cp,v.sp);
      gl.uniform4f(lens,2*v.scale/v.width,2*v.scale/v.height,2*v.centerX/v.width-1,1-2*v.centerY/v.height);
      gl.uniform1i(pass,0);gl.uniform1f(pointScale,Math.max(.68,Math.min(1.65,v.scale/350))*v.dpr);
      gl.enableVertexAttribArray(norm);gl.disableVertexAttribArray(size);gl.vertexAttrib1f(size,1);
      for(let j=0;j<ready.length;j++){
        const b=ready[j],outer=j>=model.detailed.length;
        if(j===0){gl.depthMask(true);gl.disable(gl.BLEND);gl.disable(gl.CULL_FACE);}
        if(j===model.detailed.length){gl.depthMask(false);gl.enable(gl.BLEND);gl.blendFunc(gl.ONE,gl.ONE_MINUS_SRC_ALPHA);gl.enable(gl.CULL_FACE);gl.cullFace(gl.BACK);}
        gl.uniform1i(veil,outer?1:0);gl.uniform1f(joint,b.joint);gl.uniform1f(stalk,b.stalk);
        gl.bindBuffer(gl.ARRAY_BUFFER,b.p);gl.vertexAttribPointer(pos,3,gl.FLOAT,false,0,0);
        gl.bindBuffer(gl.ARRAY_BUFFER,b.n);gl.vertexAttribPointer(norm,3,gl.FLOAT,false,0,0);
        gl.bindBuffer(gl.ELEMENT_ARRAY_BUFFER,b.f);gl.uniform3fv(ink,b.ink);gl.drawElements(gl.TRIANGLES,b.count,gl.UNSIGNED_SHORT,0);
      }
      // Transmitted-light view: show the inside through the shell, with distant
      // structures softer. All passes are registered to the same specimen camera.
      gl.depthMask(false);gl.disable(gl.DEPTH_TEST);gl.disable(gl.CULL_FACE);gl.enable(gl.BLEND);
      gl.disableVertexAttribArray(norm);gl.vertexAttrib3f(norm,0,0,1);
      for(const mode of [3,1,2]){
        gl.uniform1i(pass,mode);gl.blendFunc(gl.ONE,mode===3?gl.ONE:gl.ONE_MINUS_SRC_ALPHA);
        for(const b of light){
          gl.uniform3fv(ink,b.ink);
          if(mode===1){
            gl.disableVertexAttribArray(size);gl.vertexAttrib1f(size,1);
            gl.bindBuffer(gl.ARRAY_BUFFER,b.fibers);gl.vertexAttribPointer(pos,3,gl.FLOAT,false,0,0);
            gl.drawArrays(gl.LINES,0,b.lineCount);
          }else{
            const every=mode===3?9:1,stride=16*every;
            gl.bindBuffer(gl.ARRAY_BUFFER,b.dots);gl.vertexAttribPointer(pos,3,gl.FLOAT,false,stride,0);
            gl.enableVertexAttribArray(size);gl.vertexAttribPointer(size,1,gl.FLOAT,false,stride,12);
            gl.drawArrays(gl.POINTS,0,Math.ceil(b.points/every));
          }
        }
      }
      gl.depthMask(true);gl.enable(gl.DEPTH_TEST);
    },destroy};
  }catch{destroy();return null;}
}
// The fallback uses the same registered points and complete trees, not random dust.
// Bake the radial sprite once. Rotation never allocates one gradient per neuron.
function canvasLight(light){
  const make=(ink,haze)=>{
    const c=document.createElement('canvas');c.width=c.height=40;
    const g=c.getContext('2d'),halo=g.createRadialGradient(20,20,0,20,20,20);
    const color=(t,a)=>'rgba('+ink.map(v=>Math.round(255*(v+(1-v)*t))).join(',')+','+a+')';
    for(const [r,w,a] of (haze?[[0,0,.14],[.45,0,.065],[1,0,0]]:[[0,.74,1],[.12,.65,.98],[.27,.12,.35],[.57,0,.14],[1,0,0]]))
      halo.addColorStop(r,color(w,a));
    g.fillStyle=halo;g.fillRect(0,0,40,40);return c;
  };
  const bands=light.map(b=>({...b,screen:new Float32Array(b.dots.length/4*3),bead:make(PHOSPHOR[b.key],false),
    halo:make(PHOSPHOR[b.key],true),stroke:'rgb('+PHOSPHOR[b.key].map(c=>Math.round(255*(.28+.72*c))).join(',')+')'}));
  const at=new Float32Array(3),clamp=(x,l,h)=>Math.max(l,Math.min(h,x));
  return (g,v)=>{
    const scale=clamp(v.scale/350,.68,1.65);
    g.save();g.globalCompositeOperation='lighter';
    for(const b of bands){const {dots:p,screen:s}=b;
      for(let i=0,j=0;i<p.length;i+=4,j+=3)projectXYZ(p[i],p[i+1],p[i+2],v,s,j);
      for(let j=0;j<s.length;j+=27){
        const d=26*scale/(1-.14*s[j+2]);g.globalAlpha=clamp(.74+.4*s[j+2],.32,1);
        g.drawImage(b.halo,s[j]-d/2,s[j+1]-d/2,d,d);
      }
    }
    g.globalCompositeOperation='source-over';
    for(const b of bands){
      const pts=b.lines;g.beginPath();g.strokeStyle=b.stroke;g.lineWidth=clamp(scale*.85,.63,1.25);g.globalAlpha=.64;
      for(let k=0;k<b.runs.length;k+=2){const [lo,hi]=b.runs[k];
        for(let j=lo;j<hi;j+=6){
          projectXYZ(pts[j],pts[j+1],pts[j+2],v,at);g.moveTo(at[0],at[1]);
          projectXYZ(pts[j+3],pts[j+4],pts[j+5],v,at);g.lineTo(at[0],at[1]);
        }
      }
      g.stroke();
    }
    for(const b of bands){const {dots:p,screen:s}=b;
      for(let i=0,j=0;i<p.length;i+=4,j+=3){
        const z=s[j+2],d=(6.3+5*p[i+3])*scale/(1-.14*z);
        g.globalAlpha=(.55+.45*p[i+3])*clamp(.74+.4*z,.32,1);g.drawImage(b.bead,s[j]-d/2,s[j+1]-d/2,d,d);
      }
    }
    g.restore();
  };
}
export function canvasStructure(canvas,model){
  const g=canvas.getContext('2d');if(!g)throw Error('当前浏览器缺少画布支持');
  const illumination=canvasLight(model.light);
  const layers=[...model.coarse,...model.tissueLow],triangles=[],palettes=layers.map(m=>Array.from({length:48},(_,i)=>
    'rgb('+m.ink.map(c=>Math.min(255,Math.round(255*c*(.19+i/47*1.40)))).join(',')+')'));
  layers.forEach((m,k)=>{for(let j=0;j<m.f.length;j+=3)triangles.push({m,k,a:m.f[j]*3,b:m.f[j+1]*3,c:m.f[j+2]*3,z:0});});
  return {draw(v){
    g.setTransform(v.dpr,0,0,v.dpr,0,0);g.clearRect(0,0,v.width,v.height);
    for(const m of layers)projectMesh(m,v);
    for(const t of triangles){const p=t.m.screen;t.z=p[t.a+2]+p[t.b+2]+p[t.c+2];}
    triangles.sort((a,b)=>a.z-b.z);g.lineJoin='round';g.lineWidth=.55;
    for(const {m,k,a,b,c} of triangles){
      const p=m.screen,n=m.n,x=n[a]+n[b]+n[c],y=n[a+1]+n[b+1]+n[c+1],z=n[a+2]+n[b+2]+n[c+2];
      const d=-x*v.sy+z*v.cy,nx=x*v.cy+z*v.sy,ny=y*v.cp-d*v.sp,nz=y*v.sp+d*v.cp,sg=nz<0?-1:1;
      const l=Math.max(0,sg*(-.54*nx+.68*ny+.52*nz)/(Math.hypot(x,y,z)||1));
      const rim=(1-Math.min(1,Math.abs(nz)/(Math.hypot(x,y,z)||1)))**2,veil=k>=model.coarse.length;
      const collar=veil?Math.max(0,1-Math.abs((m.v[a+2]+m.v[b+2]+m.v[c+2])/3-(model.junction[m.key]??9))/.21):0;
      g.globalAlpha=veil?.032+.18*rim+.31*collar:1;
      const neck=m.key==='neck'?7+9*l+12*Math.sqrt(rim):0;
      g.fillStyle=g.strokeStyle=veil?'#a3b9bb':palettes[k][Math.min(47,Math.round(l*18+rim*38+neck))];
      g.beginPath();g.moveTo(p[a],p[a+1]);g.lineTo(p[b],p[b+1]);g.lineTo(p[c],p[c+1]);g.closePath();g.fill();if(!veil)g.stroke();
    }
    g.globalAlpha=1;illumination(g,v);
  }};
}
