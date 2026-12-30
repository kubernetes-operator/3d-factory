const vertexCode = `
attribute vec3 position;
attribute vec3 normal;
uniform float yaw, pitch, aspect, zoom;
varying float shade;
vec3 orient(vec3 p) {
  vec3 y = vec3(cos(yaw)*p.x-sin(yaw)*p.y,sin(yaw)*p.x+cos(yaw)*p.y,p.z);
  return vec3(y.x,sin(pitch)*y.y+cos(pitch)*y.z,cos(pitch)*y.y-sin(pitch)*y.z);
}
void main() {
  vec3 p = orient(position);
  vec3 n = orient(normal);
  shade = 0.35 + 0.56 * max(dot(n,normalize(vec3(-0.45,0.65,-0.8))),0.0);
  gl_Position = vec4(p.x*zoom/max(1.0,aspect), p.y*zoom*min(1.0,aspect), p.z*0.37, 1.0);
}`;
const fragmentCode = `
precision mediump float;
varying float shade;
void main() { gl_FragColor = vec4(vec3(0.36,0.66,0.57) * shade + vec3(0.13,0.22,0.18),1.0); }`;

export function parseSTL(bytes) {
  const data = new DataView(bytes);
  const triangles = bytes.byteLength >= 84 ? data.getUint32(80, true) : 0;
  let vertices;
  if (triangles && 84 + triangles * 50 === bytes.byteLength) {
    if (triangles > 1_000_000) throw Error("모델이 브라우저 미리보기 한도를 초과합니다.");
    vertices = new Float32Array(triangles * 9);
    for (let face = 0; face < triangles; face++) {
      for (let i = 0; i < 9; i++) vertices[face*9+i] = data.getFloat32(96 + face*50+i*4, true);
    }
  } else {
    if (bytes.byteLength > 32 * 1024 * 1024) throw Error("ASCII STL이 너무 큽니다.");
    const decoded = new TextDecoder().decode(bytes);
    const coords = [...decoded.matchAll(/\bvertex\s+([-+\d.eE]+)\s+([-+\d.eE]+)\s+([-+\d.eE]+)/g)];
    vertices = Float32Array.from(coords.flatMap(point => point.slice(1).map(Number)));
  }
  if (!vertices.length || vertices.length % 9) throw Error("STL 삼각형을 읽을 수 없습니다.");
  const bounds = [[Infinity, Infinity, Infinity], [-Infinity, -Infinity, -Infinity]];
  vertices.forEach((value, index) => {
    if (!Number.isFinite(value)) throw Error("잘못된 STL 좌표입니다.");
    const axis = index % 3;
    bounds[0][axis] = Math.min(bounds[0][axis], value);
    bounds[1][axis] = Math.max(bounds[1][axis], value);
  });
  const size = Math.max(...bounds[1].map((v,i) => v-bounds[0][i]));
  if (!(size > 0)) throw Error("STL 치수를 확인할 수 없습니다.");
  const center = bounds[1].map((v,i) => (v + bounds[0][i]) / 2);
  const buffers = new Float32Array(vertices.length * 2);
  for (let i = 0; i < vertices.length; i += 9) {
    const a = [], b = [];
    for (let k = 0; k < 3; k++) {
      a.push(vertices[i+3+k]-vertices[i+k]);
      b.push(vertices[i+6+k]-vertices[i+k]);
    }
    const n = [a[1]*b[2]-a[2]*b[1],a[2]*b[0]-a[0]*b[2],a[0]*b[1]-a[1]*b[0]];
    const len = Math.hypot(...n) || 1;
    for (let k = 0; k < 9; k++) {
      const vertex = Math.floor((i+k)/3);
      buffers[vertex*6+k%3] = (vertices[i+k]-center[k%3])*2/size;
      buffers[vertex*6+3+k%3] = n[k%3]/len;
    }
  }
  return buffers;
}

function webGLPainter(gl, mesh) {
  const compile = (kind, text) => {
    const shader = gl.createShader(kind);
    gl.shaderSource(shader,text);
    gl.compileShader(shader);
    if (!gl.getShaderParameter(shader,gl.COMPILE_STATUS)) throw Error("3D 셰이더를 초기화할 수 없습니다.");
    return shader;
  };
  const program = gl.createProgram();
  gl.attachShader(program,compile(gl.VERTEX_SHADER,vertexCode));
  gl.attachShader(program,compile(gl.FRAGMENT_SHADER,fragmentCode));
  gl.linkProgram(program);
  if (!gl.getProgramParameter(program,gl.LINK_STATUS)) throw Error("3D 화면을 열 수 없습니다.");
  gl.useProgram(program);
  gl.enable(gl.DEPTH_TEST);
  gl.bindBuffer(gl.ARRAY_BUFFER,gl.createBuffer());
  gl.bufferData(gl.ARRAY_BUFFER,mesh,gl.STATIC_DRAW);
  for (const [name, offset] of [["position",0],["normal",12]]) {
    const location = gl.getAttribLocation(program,name);
    gl.enableVertexAttribArray(location);
    gl.vertexAttribPointer(location,3,gl.FLOAT,false,24,offset);
  }
  const uniforms = Object.fromEntries(["yaw","pitch","aspect","zoom"].map(name => [name,gl.getUniformLocation(program,name)]));
  return function paint(yaw,pitch,zoom,width,height) {
    gl.viewport(0,0,width,height);
    gl.clearColor(.88,.925,.90,1);
    gl.clear(gl.COLOR_BUFFER_BIT | gl.DEPTH_BUFFER_BIT);
    for (const [key,value] of Object.entries({yaw,pitch,zoom,aspect:width/height})) gl.uniform1f(uniforms[key],value);
    gl.drawArrays(gl.TRIANGLES,0,mesh.length/6);
  };
}

function canvasPainter(context, mesh) {
  let frame, depth;
  const edge = (ax,ay,bx,by,x,y) => (bx-ax)*(y-ay)-(by-ay)*(x-ax);
  return function paint(yaw,pitch,zoom,width,height) {
    const cy = Math.cos(yaw), sy = Math.sin(yaw), cp = Math.cos(pitch), sp = Math.sin(pitch);
    const scale = zoom * Math.min(width,height) / 2;
    if (!frame || frame.width!==width || frame.height!==height) {
      frame=context.createImageData(width,height);
      depth=new Float32Array(width*height);
    }
    depth.fill(Infinity);
    const pixels = new Uint32Array(frame.data.buffer);
    const color = (r,g,b) => (255<<24) | (b<<16) | (g<<8) | r;
    pixels.fill(color(224,236,230));
    const project = i => {
      const x=mesh[i], y=mesh[i+1], z=mesh[i+2], q=sy*x+cy*y;
      return [width/2+(cy*x-sy*y)*scale,height/2-(sp*q+cp*z)*scale,cp*q-sp*z];
    };
    for (let i=0; i<mesh.length; i+=18) {
      const ny=sy*mesh[i+3]+cy*mesh[i+4], nz=cp*ny-sp*mesh[i+5];
      if (nz>=0) continue;
      const [ax,ay,az]=project(i), [bx,by,bz]=project(i+6), [cx,cyy,cz]=project(i+12);
      const area=edge(ax,ay,bx,by,cx,cyy);
      if (Math.abs(area)<.0001) continue;
      const left=Math.max(0,Math.ceil(Math.min(ax,bx,cx)-.5));
      const right=Math.min(width-1,Math.floor(Math.max(ax,bx,cx)-.5));
      const top=Math.max(0,Math.ceil(Math.min(ay,by,cyy)-.5));
      const bottom=Math.min(height-1,Math.floor(Math.max(ay,by,cyy)-.5));
      const light=-.43*(cy*mesh[i+3]-sy*mesh[i+4])+.62*(sp*ny+cp*mesh[i+5])-.76*nz;
      const shade=.35+.56*Math.max(0,Math.min(1,light));
      const pixel=color(Math.round(33+92*shade),Math.round(56+168*shade),Math.round(46+145*shade));
      for (let y=top; y<=bottom; y++) {
        for (let x=left; x<=right; x++) {
          const u=edge(bx,by,cx,cyy,x+.5,y+.5)/area;
          const v=edge(cx,cyy,ax,ay,x+.5,y+.5)/area;
          const w=1-u-v;
          if (Math.min(u,v,w)<-1e-6) continue;
          const z=u*az+v*bz+w*cz, index=y*width+x;
          if (z<depth[index]) { depth[index]=z; pixels[index]=pixel; }
        }
      }
    }
    context.putImageData(frame,0,0);
  };
}

export function setupViewer(canvas, mesh) {
  const gl = canvas.getContext("webgl", {antialias:true});
  const context = gl ? null : canvas.getContext("2d");
  if (!gl && !context) throw Error("이 브라우저는 3D 화면을 열 수 없습니다.");
  const paint = gl ? webGLPainter(gl,mesh) : canvasPainter(context,mesh);
  canvas.dataset.renderer = gl ? "webgl" : "canvas2d";
  let yaw = -.65, pitch = .52, zoom = .69, cursor, frame;
  const drawNow = () => {
    frame = undefined;
    const {width,height} = canvas.getBoundingClientRect();
    if (!width || !height) return;
    const scale = Math.min(window.devicePixelRatio || 1,gl ? 2 : 1.35);
    const w = Math.round(width*scale), h = Math.round(height*scale);
    if (canvas.width!==w || canvas.height!==h) { canvas.width=w; canvas.height=h; }
    paint(yaw,pitch,zoom,w,h);
  };
  const draw = () => { if (frame===undefined) frame=requestAnimationFrame(drawNow); };
  const scale = factor => { zoom = Math.min(3.2,Math.max(.3,zoom*factor)); draw(); };
  canvas.addEventListener("pointerdown", event => { cursor = [event.clientX,event.clientY]; canvas.setPointerCapture(event.pointerId); });
  canvas.addEventListener("pointerup", () => { cursor = null; });
  canvas.addEventListener("pointercancel", () => { cursor = null; });
  canvas.addEventListener("pointermove", event => {
    if (!cursor) return;
    yaw += (event.clientX-cursor[0])*.012; pitch += (event.clientY-cursor[1])*.012;
    cursor = [event.clientX,event.clientY]; draw();
  });
  canvas.addEventListener("wheel", event => { event.preventDefault(); scale(Math.exp(-event.deltaY*.001)); }, {passive:false});
  canvas.addEventListener("keydown", event => {
    const keys = {ArrowLeft:[-.12,0],ArrowRight:[.12,0],ArrowUp:[0,.12],ArrowDown:[0,-.12]};
    if (!keys[event.key]) return;
    event.preventDefault();
    yaw += keys[event.key][0]; pitch += keys[event.key][1]; draw();
  });
  const observer = new ResizeObserver(draw); observer.observe(canvas);
  draw();
  return {scale, draw, reset() { yaw=-.65; pitch=.52; zoom=.69; draw(); }, close() {
    observer.disconnect();
    if (frame!==undefined) cancelAnimationFrame(frame);
    gl?.getExtension("WEBGL_lose_context")?.loseContext();
  }};
}
