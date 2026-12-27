'use strict';

// Mô hình 3D minh họa, không cần thư viện hay kết nối bên ngoài khi mở file://.
function createCoreScene(canvas) {
  const gl = canvas.getContext('webgl', { alpha: true, antialias: true });
  const fallback = () => {
    canvas.hidden = true;
    return { update() {}, play() {} };
  };
  if (!gl) return fallback();
  const program = gl.createProgram();
  function shader(type, source) {
    const compiled = gl.createShader(type);
    gl.shaderSource(compiled, source);
    gl.compileShader(compiled);
    gl.attachShader(program, compiled);
    gl.deleteShader(compiled);
  }
  shader(gl.VERTEX_SHADER, `
    attribute vec3 position, tint;
    varying vec3 color;
    uniform vec2 scale;
    uniform float offset;
    void main(){
      gl_Position = vec4((position.x + offset) * scale.x,
        (position.y * .88 - position.z * .475) * scale.y,
        -(position.y * .475 + position.z * .88) * .05, 1.0);
      color = tint;
    }`);
  shader(gl.FRAGMENT_SHADER, `
    precision mediump float;
    varying vec3 color;
    void main(){ gl_FragColor = vec4(color,1.0); }`);
  gl.linkProgram(program);
  if (!gl.getProgramParameter(program, gl.LINK_STATUS)) return fallback();
  gl.useProgram(program);
  gl.enable(gl.DEPTH_TEST);
  const scale = gl.getUniformLocation(program, 'scale');
  const offset = gl.getUniformLocation(program, 'offset');
  gl.bindBuffer(gl.ARRAY_BUFFER, gl.createBuffer());
  ['position', 'tint'].forEach((name, i) => {
    const index = gl.getAttribLocation(program, name);
    gl.enableVertexAttribArray(index);
    gl.vertexAttribPointer(index, 3, gl.FLOAT, false, 24, i * 12);
  });

  const white = [.84,.95,1], aqua = [.25,.9,.75], blue = [.44,.73,.97];
  const dark = [.12,.33,.44], emerald = [.1,.57,.52], wire = [.36,.62,.7];
  const vertices = [];
  const quad = (a,b,c,d,tint,light) => {
    const color = tint.map(v => v * light);
    for (const pt of [a,b,c,c,d,a]) vertices.push(...pt,...color);
  };
  function box(x,y,z,w,h,d,tint,angle = -.38) {
    const cos = Math.cos(angle), sin = Math.sin(angle);
    const p = (i,j,k) => [x + (i*w*cos + k*d*sin)/2, y + h*j/2, z + (k*d*cos - i*w*sin)/2];
    quad(p(-1,1,-1),p(1,1,-1),p(1,1,1),p(-1,1,1),tint,1);
    quad(p(-1,-1,1),p(1,-1,1),p(1,1,1),p(-1,1,1),tint,.89);
    for (const side of [-1,1]) quad(p(side,-1,1),p(side,1,1),p(side,1,-1),p(side,-1,-1),tint,.65);
  }
  function drum(x,y,r,h,tint) {
    const ring = (i,dy) => [x + r*Math.cos(i*Math.PI/20), y + dy, r*Math.sin(i*Math.PI/20)];
    for (let i=0; i<40; i++) {
      const a = ring(i,h/2), b = ring(i+1,h/2), center = [x,y+h/2,0];
      quad(a,b,ring(i+1,-h/2),ring(i,-h/2),tint,.7 + .22*Math.sin(i*Math.PI/20 - .6));
      quad(center,a,b,center,tint,1);
    }
  }
  function model(name,x,center) {
    const color = center ? aqua : blue;
    drum(x,-.85,1.21,.12,dark);
    drum(x,-.75,1.1,.07,center ? emerald : wire);
    if (/SQLite|ClickHouse|Chỉ mục|Danh mục/.test(name)) {
      for (let i=0; i<3; i++) drum(x,-.47+i*.48,.73,.42,i===2 ? white : color);
    } else if (/MCP|Máy chủ|Mô hình/.test(name)) {
      for (let i=0; i<3; i++) {
        box(x,-.49+i*.47,0,1.55,.4,1.14,i===2 ? color : white,.0);
        box(x-.46,-.49+i*.47,.58,.36,.105,.025,dark,0);
        box(x+.5,-.49+i*.47,.58,.14,.12,.025,emerald,0);
      }
    } else if (/Tài khoản/.test(name)) {
      drum(x,-.4,.65,.59,color);
      drum(x,.37,.42,.77,white);
    } else {
      box(x,-.01,0,1.26,1.54,.18,color,0);
      box(x+.12,-.1,.14,1.23,1.49,.1,white,0);
      for (let i=0; i<4; i++) box(x+(i===3?0:.1),.36-.27*i,.21,i===3?.59:.86,.1,.04,i ? wire : emerald,0);
    }
  }
  let extent, count, frame, last = 0, progress = .23;
  let names = [], active = false;
  function draw(now) {
    gl.clear(gl.COLOR_BUFFER_BIT | gl.DEPTH_BUFFER_BIT);
    gl.uniform1f(offset,0);
    gl.drawArrays(gl.TRIANGLES,0,count);
    if (last && now) progress = (progress + Math.min(now-last,100)/4600) % 1;
    gl.uniform1f(offset,extent*(progress*2-1));
    gl.drawArrays(gl.TRIANGLES,count,vertices.length/6-count);
    if (now) last = now;
    if (active && now) frame = requestAnimationFrame(draw);
  }
  function update(next) {
    names = next;
    if (!canvas.clientWidth || !canvas.clientHeight || !names.length) return;
    const ratio = Math.min(devicePixelRatio || 1,2);
    canvas.width = Math.round(canvas.clientWidth*ratio);
    canvas.height = Math.round(canvas.clientHeight*ratio);
    gl.viewport(0,0,canvas.width,canvas.height);
    const unit = Math.min(canvas.height/3.55, canvas.width/11);
    gl.uniform2f(scale,2*unit/canvas.width,2*unit/canvas.height);
    extent = canvas.width*.32/unit;
    vertices.length = 0;
    box(0,-.46,0,extent*2,.06,.11,wire,0);
    names.forEach((name,i) => model(name,(i-1)*extent,i===1));
    count = vertices.length/6;
    box(0,-.38,0,.34,.34,.34,aqua);
    gl.bufferData(gl.ARRAY_BUFFER,new Float32Array(vertices),gl.STATIC_DRAW);
    draw();
  }
  function play(enabled) {
    if (enabled === active) return;
    active = enabled;
    last = 0;
    if (enabled) frame = requestAnimationFrame(draw);
    else cancelAnimationFrame(frame);
  }
  canvas.addEventListener('webglcontextlost', () => { play(false); canvas.hidden = true; });
  new ResizeObserver(() => update(names)).observe(canvas);
  return { update, play };
}
