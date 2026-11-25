/* Static anatomy only. Every point, density mark and line endpoint is a
 * position in the atlas. The live measurement layer is a separate canvas. */
const VERTEX = `
precision highp float;
attribute vec3 position;
attribute vec4 ink;
attribute vec3 normal;
uniform vec4 camera;    // cos(yaw), sin(yaw), cos(pitch), sin(pitch)
uniform vec4 lens;      // clip scale x/y, point scale in CSS pixels, DPR
uniform lowp int pass;  // density, connections, individual neurons, traced neurites
varying mediump vec3 tint;
varying mediump float light;
void main() {
  float side = position.x * camera.x + position.z * camera.y;
  float depth = -position.x * camera.y + position.z * camera.x;
  float up = position.y * camera.z - depth * camera.w;
  float w = position.y * camera.w + depth * camera.z;
  float q = 1.0 - .14 * w;
  gl_Position = vec4(side * lens.x, up * lens.y - .01 * q, 0.0, q);

  float front = smoothstep(-.52, .52, w);
  float nz = -normal.x * camera.y + normal.z * camera.x;
  vec3 n = vec3(normal.x * camera.x + normal.z * camera.y,
                normal.y * camera.z - nz * camera.w,
                normal.y * camera.w + nz * camera.z);
  float rim = length(n) - abs(n.z);
  float key = max(0.0, dot(n, vec3(-.48,.76,.43)));
  tint = mix(ink.rgb * vec3(.50, .64, .62), ink.rgb, .33 + .67 * front);
  tint = mix(tint, vec3(.80,.95,.96), .15 * rim);
  light = min(.99, (.47 + front * .44) * ink.a * (1.0 + .24 * rim + .24 * key));
  float diameter = pass == 0 ? (22.0 + 9.0 * front)
                             : (4.0 + 2.1 * front) * ink.a;
  gl_PointSize = max(1.5, diameter * lens.z / q) * lens.w;
}`;

const FRAGMENT = `
precision mediump float;
uniform lowp int pass;
varying mediump vec3 tint;
varying mediump float light;
void main() {
  vec3 rgb = tint;
  float alpha;
  if (pass == 1 || pass == 3) {
    alpha = pass == 3 ? .29 + .43 * light : .055 + .19 * light;
  } else {
    vec2 uv = gl_PointCoord * 2.0 - 1.0;
    float r2 = dot(uv, uv);
    if (r2 >= 1.0) discard;
    float edge = 1.0 - r2;
    float soft = edge * edge * edge;
    if (pass == 0) {
      alpha = soft * (.055 + .10 * light);
    } else {
      float core = 1.0 - smoothstep(.018, .19, r2);
      rgb = mix(rgb, vec3(.94, .99, 1.0), .34 * core);
      alpha = light * (.20 * soft + .80 * core);
    }
  }
  gl_FragColor = vec4(rgb * alpha, alpha);
}`;

// Pigments stay with the anatomical group in both rendering paths. These
// are unlit structural colors, separate from the measured activity overlay.
export const ANATOMY_INK = {
  core:[212,229,232], left:[76,211,187], right:[137,196,225], tract:[170,213,203]
};
export function anatomyPigment(x, group) {
  if (group === 0) return ANATOMY_INK.core;
  if (group === 2) return ANATOMY_INK.tract;
  const left = group === 1 ? x < 0 : group === 3 || group === 5;
  return left ? ANATOMY_INK.left : ANATOMY_INK.right;
}

// The density gradient gives the cloud a soft rim as the viewer moves. It
// changes illumination only: no fitted surface, synthetic neurons or edges.
function densityNormals(nodes) {
  const bins=new Map(), span=.16;
  const index=(x,y,z)=>((x+16)*32+y+16)*32+z+16;
  const cell=(x)=>Math.floor(x/span);
  for (const [x,y,z] of nodes) {
    const k=index(cell(x),cell(y),cell(z));
    let b=bins.get(k);
    if (!b) { b=[0,0,0,0]; bins.set(k,b); }
    b[0]+=x; b[1]+=y; b[2]+=z; b[3]++;
  }
  for (const b of bins.values()) {
    b[0]/=b[3]; b[1]/=b[3]; b[2]/=b[3]; b[3]=Math.sqrt(b[3]);
  }
  const inv=1/(span*span), out=new Float32Array(nodes.length*3);
  nodes.forEach(([x,y,z],i)=>{
    const ix=cell(x),iy=cell(y),iz=cell(z);
    let nx=0,ny=0,nz=0,total=0;
    for (let a=-1;a<=1;a++) for (let b=-1;b<=1;b++) for (let c=-1;c<=1;c++) {
      const near=bins.get(index(ix+a,iy+b,iz+c)); if (!near) continue;
      const dx=x-near[0],dy=y-near[1],dz=z-near[2];
      const k=1-(dx*dx+dy*dy+dz*dz)*inv; if (k<=0) continue;
      const weight=near[3]*k*k;
      nx+=dx*weight; ny+=dy*weight; nz+=dz*weight; total+=weight;
    }
    const mag=Math.max(.035*total,Math.hypot(nx,ny,nz),1e-8);
    out[3*i]=nx/mag; out[3*i+1]=ny/mag; out[3*i+2]=nz/mag;
  });
  return out;
}

/** Owns one transparent canvas. The caller sizes its drawing buffer on
 * resize, and redraws only when the camera changes. No frame loop or readback. */
export function createBrainLayer(canvas, nodes, edges) {
  if (!canvas || !nodes.length) return null;
  let gl;
  try {
    gl = canvas.getContext("webgl", {alpha:true, premultipliedAlpha:true,
      depth:false, stencil:false, antialias:true, preserveDrawingBuffer:false});
  } catch { return null; }
  if (!gl) return null;

  let program, ended=false;
  const buffers=[], shaders=[];
  const lost = () => { ended=true; };
  function destroy() {
    ended=true;
    canvas.removeEventListener("webglcontextlost", lost);
    for (const b of buffers.splice(0)) gl.deleteBuffer(b);
    if (program) { gl.deleteProgram(program); program=null; }
    for (const s of shaders.splice(0)) gl.deleteShader(s);
  }
  function upload(target, data) {
    const b=gl.createBuffer();
    if (!b) throw new Error("atlas buffer");
    buffers.push(b); gl.bindBuffer(target, b); gl.bufferData(target, data, gl.STATIC_DRAW);
    return b;
  }
  try {
    // Only actual sampled pairs are indexed; edge weights are not activity.
    const wide=nodes.length>65536;
    if (wide && !gl.getExtension("OES_element_index_uint")) return null;
    const Index=wide?Uint32Array:Uint16Array, type=wide?gl.UNSIGNED_INT:gl.UNSIGNED_SHORT;
    program=gl.createProgram();
    if (!program) return null;
    for (const [stage, source] of [[gl.VERTEX_SHADER, VERTEX], [gl.FRAGMENT_SHADER, FRAGMENT]]) {
      const shader=gl.createShader(stage);
      if (!shader) throw new Error("atlas shader");
      shaders.push(shader);
      gl.shaderSource(shader, source); gl.compileShader(shader); gl.attachShader(program, shader);
    }
    gl.linkProgram(program);
    if (!gl.getProgramParameter(program, gl.LINK_STATUS)) throw new Error("atlas shader link");
    gl.useProgram(program);
    const camera=gl.getUniformLocation(program,"camera"), lens=gl.getUniformLocation(program,"lens");
    const pass=gl.getUniformLocation(program,"pass");

    const count=nodes.length, vertices=new Float32Array(count*7);
    for (let i=0; i<count; i++) {
      const [x,y,z,group]=nodes[i], off=i*7;
      const pigment=anatomyPigment(x,group);
      vertices[off]=x; vertices[off+1]=y; vertices[off+2]=z;
      for (let c=0; c<3; c++) vertices[off+3+c]=pigment[c]/255;
      vertices[off+6]=group<3 ? 1.12 : .77; // keep dense lamina clusters translucent
    }
    const dots=upload(gl.ARRAY_BUFFER, vertices);
    const position=gl.getAttribLocation(program,"position"),ink=gl.getAttribLocation(program,"ink");
    for (const [loc,size,offset] of [[position,3,0],[ink,4,12]]) {
      gl.enableVertexAttribArray(loc); gl.vertexAttribPointer(loc,size,gl.FLOAT,false,28,offset);
    }
    upload(gl.ARRAY_BUFFER,densityNormals(nodes));
    const normal=gl.getAttribLocation(program,"normal");
    gl.enableVertexAttribArray(normal); gl.vertexAttribPointer(normal,3,gl.FLOAT,false,0,0);
    const pairs=new Index(edges.length*2);
    edges.forEach(([a,b],i)=>{ pairs[2*i]=a; pairs[2*i+1]=b; });
    const connections=upload(gl.ELEMENT_ARRAY_BUFFER,pairs);
    const support=Index.from({length:Math.ceil(count/9)},(_,i)=>i*9);
    const density=upload(gl.ELEMENT_ARRAY_BUFFER,support);
    if (gl.getError()!==gl.NO_ERROR) throw new Error("atlas upload");

    gl.enable(gl.BLEND); gl.blendFunc(gl.ONE,gl.ONE_MINUS_SRC_ALPHA);
    gl.clearColor(0,0,0,0);
    canvas.addEventListener("webglcontextlost",lost);
    let branches=null,branchVertices=0;
    return {
      setArbors(lines){
        if(ended||gl.isContextLost())return;
        if(branches){gl.bindBuffer(gl.ARRAY_BUFFER,branches);gl.bufferData(gl.ARRAY_BUFFER,lines,gl.STATIC_DRAW);}
        else branches=upload(gl.ARRAY_BUFFER,lines);
        branchVertices=lines.length/3;
      },
      draw({cy,sy,cp,sp,width,height,scale,dpr}) {
        if (ended || gl.isContextLost()) return false;
        gl.viewport(0,0,canvas.width,canvas.height);
        gl.clear(gl.COLOR_BUFFER_BIT);
        gl.uniform4f(camera,cy,sy,cp,sp);
        gl.uniform4f(lens,2*scale/width,2*scale/height,Math.max(.58,Math.min(1.8,scale/370)),dpr);
        gl.uniform1i(pass,0); gl.bindBuffer(gl.ELEMENT_ARRAY_BUFFER,density);
        gl.drawElements(gl.POINTS,support.length,type,0);
        gl.uniform1i(pass,1); gl.bindBuffer(gl.ELEMENT_ARRAY_BUFFER,connections);
        gl.drawElements(gl.LINES,pairs.length,type,0);
        if(branchVertices){
          gl.uniform1i(pass,3);gl.bindBuffer(gl.ARRAY_BUFFER,branches);gl.vertexAttribPointer(position,3,gl.FLOAT,false,0,0);
          gl.disableVertexAttribArray(ink);gl.vertexAttrib4f(ink,.77,.89,.82,1);
          gl.disableVertexAttribArray(normal);gl.vertexAttrib3f(normal,0,0,0);
          gl.drawArrays(gl.LINES,0,branchVertices);
          gl.bindBuffer(gl.ARRAY_BUFFER,dots);gl.vertexAttribPointer(position,3,gl.FLOAT,false,28,0);
          gl.enableVertexAttribArray(ink);gl.enableVertexAttribArray(normal);
        }
        gl.uniform1i(pass,2); gl.drawArrays(gl.POINTS,0,count);
        return true;
      },
      destroy,
    };
  } catch {
    destroy();
    return null;
  }
}
