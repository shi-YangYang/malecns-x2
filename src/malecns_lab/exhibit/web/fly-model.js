/* Original, schematic fruit fly, built in specimen coordinates: +z toward
 * the head, +y dorsal. This is an orientation guide, not neural telemetry.
 * A tiny depth-buffered renderer keeps the wings translucent above/below
 * the body even without WebGL. The caller owns the only camera and clock. */
const TAU = 2 * Math.PI;
const V = [], body = [], details = [], wings = [];
const material = (r,g,b,gloss=0,alpha=1) => [r,g,b,gloss,alpha];
const amber = material(228,155,79,.14), ochre = material(198,124,59,.14);
const chestnut = material(118,68,42,.13), umber = material(84,53,42,.12);
const honey = material(246,186,105,.20), joint = material(218,159,98,.15);
const eye = [material(208,53,58,.34),material(221,61,58,.36),material(199,49,56,.32)];
const leg = material(215,156,95), tarsus = material(199,161,121);
const spine = material(121,88,74), edge = material(216,236,250,0,.84);
const vein = material(183,219,237,0,.65), fine = material(179,200,234,0,.50);
const membrane = material(139,205,231,.40,.32), pearl = material(178,189,242,.44,.29);
function vertex([x,y,z], n=[0,1,0]) {
  const unit = 1/(Math.hypot(...n)||1);
  return V.push([x,y,z,n[0]*unit,n[1]*unit,n[2]*unit])-1;
}
function triangle(out,a,b,c,m) {
  const p=V[a], q=V[b], r=V[c], ax=q[0]-p[0], ay=q[1]-p[1], az=q[2]-p[2];
  const bx=r[0]-p[0], by=r[1]-p[1], bz=r[2]-p[2];
  if ((ay*bz-az*by)*p[3]+(az*bx-ax*bz)*p[4]+(ax*by-ay*bx)*p[5]<0) [b,c]=[c,b];
  out.push([a,b,c,m]);
}
function shell(center,radius,coat,longs=16,lats=9) {
  const rings=[];
  for (let j=0;j<=lats;j++) {
    const row=[], phi=Math.PI*(j/lats-.5);
    for (let i=0;i<longs;i++) {
      const theta=TAU*i/longs, n=[Math.sin(theta)*Math.cos(phi),Math.sin(phi),Math.cos(theta)*Math.cos(phi)];
      row.push(vertex(n.map((v,k)=>center[k]+v*radius[k]),n.map((v,k)=>v/radius[k])));
    }
    rings.push(row);
  }
  for (let j=0;j<lats;j++) for (let i=0;i<longs;i++) {
    const h=(i+1)%longs, a=rings[j], b=rings[j+1];
    const m=typeof coat==="function" ? coat(i,j) : coat;
    triangle(body,a[i],a[h],b[h],m); triangle(body,a[i],b[h],b[i],m);
  }
}
function stroke(out,points,widths,ink) {
  let a=vertex(points[0]);
  for (let k=1;k<points.length;k++) {
    const b=vertex(points[k]);
    out.push([a,b,typeof widths==="number"?widths:widths[k-1],ink]);
    a=b;
  }
}
// The narrowing, banded abdomen is one continuous shell, not a stack of beads.
const profile = [
  [.02,.13,.13,ochre],[-.15,.225,.19,amber],[-.29,.27,.22,chestnut],
  [-.325,.263,.216,amber],[-.475,.291,.237,chestnut],[-.515,.28,.228,amber],
  [-.67,.267,.217,chestnut],[-.72,.248,.203,ochre],[-.856,.220,.180,chestnut],
  [-.917,.186,.157,ochre],[-1.015,.149,.130,umber],[-1.073,.114,.102,chestnut],
  [-1.146,.075,.071,umber],[-1.20,.007,.011,umber]
];
const abdomen = profile.map(([z,rx,ry],j)=>{
  const prev=profile[Math.max(0,j-1)], next=profile[Math.min(profile.length-1,j+1)];
  const slope=(next[1]-prev[1])/(next[0]-prev[0]);
  return Array.from({length:20},(_,i)=>{
    const t=TAU*i/20, x=Math.cos(t), y=Math.sin(t);
    return vertex([rx*x,.012-.055*z+ry*y,z],[x,y*rx/ry,-slope]);
  });
});
for (let j=0;j<abdomen.length-1;j++) for (let i=0;i<20;i++) {
  const a=abdomen[j], b=abdomen[j+1], h=(i+1)%20;
  // The tapered fascia is darkest on the back; leave the underside warm.
  const m=(Math.sin(TAU*(i+.5)/20)<-.45 && profile[j][3]===chestnut) ? ochre : profile[j][3];
  triangle(body,a[i],a[h],b[h],m); triangle(body,a[i],b[h],b[i],m);
}
shell([0,.052,.115],[.277,.257,.374],ochre);
shell([0,.052,.517],[.299,.234,.214],honey);
for (const s of [-1,1]) {
  shell([s*.200,.068,.567],[.161,.187,.155],(i,j)=>eye[(i*7+j*5+(j>>1))%3],18,12);
  // Short clubs and finely branched aristae, characteristic of a fruit fly.
  shell([s*.102,.072,.735],[.044,.055,.049],ochre,8,5);
  const base=[s*.128,.098,.747], mid=[s*.188,.18,.822], tip=[s*.32,.255,.873];
  stroke(details,[base,mid,tip],[.015,.009],tarsus);
  for (let i=0;i<4;i++) {
    const q=.18*i, p=mid.map((c,k)=>c+(tip[k]-c)*q);
    stroke(details,[p,[p[0]+s*.013,p[1]+.050*(1-q*.5),p[2]+.017]],.006,tarsus);
  }
  // Three different articulated legs on each side, sharing the thoracic origin.
  const legs = [
    [[.12,-.05,.29],[.25,-.20,.39],[.46,-.29,.57],[.42,-.48,.74],[.48,-.51,.87]],
    [[.15,-.08,.10],[.28,-.22,.10],[.58,-.20,.015],[.72,-.42,.05],[.83,-.44,.00]],
    [[.16,-.055,-.07],[.29,-.18,-.20],[.48,-.19,-.53],[.64,-.40,-.81],[.74,-.41,-.94]]
  ];
  for (const chain of legs) {
    const p=chain.map(([x,y,z])=>[s*x,y,z]);
    stroke(details,p.slice(0,4),[.039,.032,.019],leg);
    stroke(details,p.slice(3),.013,tarsus);
  }
  stroke(details,[[s*.18,-.01,-.12],[s*.346,.015,-.305]],.018,leg);
  shell([s*.347,.021,-.307],[.042,.045,.047],honey,8,5); // haltere
  // Soft longitudinal markings and a few bristles on the thorax.
  stroke(details,[[s*.087,.255,.333],[s*.106,.294,.17],[s*.097,.288,.015],[s*.082,.239,-.12]],.014,joint);
  for (const [x,y,z] of [[.15,.222,.30],[.19,.226,.17],[.22,.184,-.02],[.18,.194,-.12]]) {
    stroke(details,[[s*x,y,z],[s*(x+.035),y+.059,z-.030]],.009,spine);
  }
}
shell([0,-.084,.676],[.069,.069,.104],amber,10,6);
shell([0,-.126,.739],[.057,.042,.050],joint,9,5);

// Parametric cambered membranes. All markings live on the same 3D surface
// as their wing, rather than being painted on the screen in a fixed view.
function membranePoint(s,t,u) {
  const chord=.265*Math.pow(Math.max(0,Math.sin(Math.PI*Math.pow(t,1.35))),.60);
  const along=u*chord*(u<0?1.10:.76);
  return [s*(.17+1.13*t+.69*along),
    .19+.25*Math.sin(Math.PI*t*.77)+.058*(1-u*u)*Math.sin(Math.PI*t)-.036*along,
    .120-1.20*t+.725*along];
}
for (const s of [-1,1]) {
  const faces=[], lines=[], P=(t,u)=>membranePoint(s,t,u);
  const times=[0,.08,.17,.28,.40,.53,.65,.76,.85,.925,.975,1];
  const lanes=[-1,-.5,0,.5,1], rows=times.map(t=>lanes.map(u=>vertex(P(t,u),[s*.10,.97,.22])));
  for (let j=0;j<times.length-1;j++) for (let i=0;i<4;i++) {
    const a=rows[j], b=rows[j+1], m=i===0 || i===1&&j>6 ? pearl : membrane;
    triangle(faces,a[i],a[i+1],b[i+1],m); triangle(faces,a[i],b[i+1],b[i],m);
  }
  for (const u of [-1,1]) stroke(lines,times.map(t=>P(t,u)),u>0?.016:.011,edge);
  const trace=(pairs,w,m)=>stroke(lines,pairs.map(([t,u])=>P(t,u)),w,m);
  trace([[.02,0],[.16,.10],[.38,.37],[.63,.53],[.83,.74],[.95,.97]],.011,vein);
  trace([[.11,-.21],[.30,-.13],[.50,-.09],[.76,-.045],[.998,0]],.011,vein);
  trace([[.10,-.38],[.27,-.61],[.52,-.53],[.73,-.57],[.91,-.91]],.009,vein);
  trace([[.41,.41],[.46,-.10]],.009,fine);
  trace([[.59,-.07],[.62,-.55]],.010,vein);
  wings.push({faces,lines,middle:rows[6][2]});
}

/** All camera rotations come from the brain. The fly needs no animation loop. */
export function createFlyModel(canvas) {
  const ctx=canvas.getContext("2d");
  if (!ctx) throw new Error("果蝇模型画布不可用");
  const tx=new Float32Array(V.length), ty=new Float32Array(V.length), tz=new Float32Array(V.length);
  const light=new Float32Array(V.length), sheen=new Float32Array(V.length);
  let pixels, data, depth, w=0, h=0, scale=1, density=1, lastYaw, lastPitch;
  function blend(p,r,g,b,alpha) {
    if (alpha>=.999) {data[p]=r;data[p+1]=g;data[p+2]=b;data[p+3]=255;return;}
    const out=alpha+(data[p+3]/255)*(1-alpha), k=alpha/out;
    data[p]+=(r-data[p])*k;data[p+1]+=(g-data[p+1])*k;
    data[p+2]+=(b-data[p+2])*k;data[p+3]=255*out;
  }
  function face([a,b,c,m],glass) {
    const ax=tx[a], ay=ty[a], bx=tx[b], by=ty[b], cx=tx[c], cy=ty[c];
    const abx=bx-ax, aby=by-ay, acx=cx-ax, acy=cy-ay, det=abx*acy-aby*acx;
    if (Math.abs(det)<.008 || (!glass && det>=0)) return;
    const minX=Math.max(0,Math.ceil(Math.min(ax,bx,cx)-.5)), maxX=Math.min(w-1,Math.floor(Math.max(ax,bx,cx)-.5));
    const minY=Math.max(0,Math.ceil(Math.min(ay,by,cy)-.5)), maxY=Math.min(h-1,Math.floor(Math.max(ay,by,cy)-.5));
    const du=acy/det, dv=-aby/det, uY=-acx/det, vY=abx/det;
    const dzb=tz[b]-tz[a], dzc=tz[c]-tz[a], dlb=light[b]-light[a], dlc=light[c]-light[a];
    const dsb=sheen[b]-sheen[a], dsc=sheen[c]-sheen[a];
    for (let y=minY;y<=maxY;y++) {
      const ry=y+.5-ay, rx=minX+.5-ax;
      let u=rx*du+ry*uY, v=rx*dv+ry*vY;
      for (let x=minX,p=y*w+x;x<=maxX;x++,p++,u+=du,v+=dv) {
        if (u<0 || v<0 || u+v>1) continue;
        const z=tz[a]+u*dzb+v*dzc;
        if (z<depth[p]) continue;
        const l=glass?.94+.12*light[a]:light[a]+u*dlb+v*dlc;
        const glint=255*m[3]*(sheen[a]+u*dsb+v*dsc);
        blend(p*4,m[0]*l+glint,m[1]*l+glint*.96,m[2]*l+glint*.92,m[4]);
        if (!glass) depth[p]=z;
      }
    }
  }
  function line([a,b,thick,ink]) {
    const ax=tx[a], ay=ty[a], bx=tx[b], by=ty[b], vx=bx-ax, vy=by-ay, len=vx*vx+vy*vy;
    const rad=Math.max(density*.22,thick*scale*.5), r=rad+.7;
    const x0=Math.max(0,Math.floor(Math.min(ax,bx)-r)), x1=Math.min(w-1,Math.ceil(Math.max(ax,bx)+r));
    const y0=Math.max(0,Math.floor(Math.min(ay,by)-r)), y1=Math.min(h-1,Math.ceil(Math.max(ay,by)+r));
    for (let y=y0;y<=y1;y++) for (let x=x0,p=y*w+x;x<=x1;x++,p++) {
      const dx=x+.5-ax, dy=y+.5-ay, t=Math.min(1,Math.max(0,(dx*vx+dy*vy)/(len||1)));
      const z=tz[a]+(tz[b]-tz[a])*t+.004;
      if (z<depth[p]) continue;
      const qx=dx-t*vx, qy=dy-t*vy, d=qx*qx+qy*qy;
      if (d>=r*r) continue;
      const coverage=Math.min(1,r-Math.sqrt(d));
      blend(p*4,ink[0],ink[1],ink[2],ink[4]*coverage);
      if (ink[4]===1 && coverage>.70) depth[p]=z;
    }
  }
  return {
    draw(view) {
      const {cy,sy,cp,sp,yaw,pitch}=view;
      density=Math.min(2,Math.max(1.5,window.devicePixelRatio||1));
      const width=Math.max(1,Math.round(canvas.clientWidth*density)), height=Math.max(1,Math.round(canvas.clientHeight*density));
      if (w!==width || h!==height) {
        canvas.width=w=width;canvas.height=h=height;
        pixels=ctx.createImageData(w,h);data=pixels.data;depth=new Float32Array(w*h);
      } else if (yaw===lastYaw && pitch===lastPitch) return;
      lastYaw=yaw;lastPitch=pitch;data.fill(0);depth.fill(-Infinity);
      let minX=Infinity,maxX=-Infinity,minY=Infinity,maxY=-Infinity;
      for (let i=0;i<V.length;i++) {
        const [x,y,rawZ,nx,ny,nz]=V[i], z=rawZ+.11;
        const sx=x*cy+z*sy, dz=-x*sy+z*cy, v=y*cp-dz*sp, front=y*sp+dz*cp;
        const perspective=1/(1-.10*front), u=sx*perspective, up=v*perspective;
        tx[i]=u;ty[i]=-up;tz[i]=front;
        minX=Math.min(minX,u);maxX=Math.max(maxX,u);minY=Math.min(minY,-up);maxY=Math.max(maxY,-up);
        const mx=nx*cy+nz*sy, mz=-nx*sy+nz*cy, my=ny*cp-mz*sp, f=ny*sp+mz*cp;
        light[i]=.54+.46*Math.max(0,-.40*mx+.72*my+.57*f)+.12*Math.max(0,.82*mx-.22*my+.33*f);
        sheen[i]=Math.pow(Math.max(0,-.225*mx+.407*my+.885*f),19);
      }
      scale=Math.min(w*.40,h*.51,w*.92/(maxX-minX),h*.90/(maxY-minY));
      // Fixed framing normally; nudge only at extremes to keep every wingtip in view.
      const ox=Math.max(w*.04-minX*scale,Math.min(w*.96-maxX*scale,w*.50));
      const oy=Math.max(h*.05-minY*scale,Math.min(h*.95-maxY*scale,h*.48));
      for (let i=0;i<V.length;i++) {tx[i]=ox+tx[i]*scale;ty[i]=oy+ty[i]*scale;}
      for (const f of body) face(f,false);
      for (const seg of details) line(seg);
      const first=tz[wings[0].middle]<=tz[wings[1].middle]?0:1;
      for (const n of [first,1-first]) {
        for (const f of wings[n].faces) face(f,true);
        for (const seg of wings[n].lines) line(seg);
      }
      ctx.putImageData(pixels,0,0);
      canvas.dataset.viewYaw=String(yaw);canvas.dataset.viewPitch=String(pitch);
    }
  };
}
