(() => {
  "use strict";
  /* Backgrounds behind the chat: painted sky, schoolyard, halo and blast. */
  const skies = [
    { id: "day", name: "Ban ngày", light: true },
    { id: "night", name: "Ban đêm", light: false },
    { id: "aurora", name: "Cực quang tối", light: false },
    { id: "dawn", name: "Cực quang sáng", light: true },
  ];
  const vertex = `attribute vec2 a; void main() { gl_Position = vec4(a, 0., 1.); }`;
  // One sky per scene. The weights cross-fade when the scene changes.
  const fragment = `
precision highp float;
uniform vec2 size;
uniform float time;
uniform vec4 mixing;
uniform vec2 look;

float hash(vec2 p) {
  p = fract(p * vec2(123.34, 456.21));
  p += dot(p, p + 45.32);
  return fract(p.x * p.y);
}
float noise(vec2 p) {
  vec2 i = floor(p), f = fract(p);
  f = f * f * (3. - 2. * f);
  return mix(mix(hash(i), hash(i + vec2(1, 0)), f.x),
             mix(hash(i + vec2(0, 1)), hash(i + vec2(1, 1)), f.x), f.y);
}
float fbm(vec2 p) {
  float v = 0., a = .5;
  for (int i = 0; i < 5; i++) {
    v += a * noise(p);
    p = mat2(1.6, 1.2, -1.2, 1.6) * p + 7.1;
    a *= .5;
  }
  return v;
}
float stars(vec2 p, float scale, float amount) {
  vec2 cell = floor(p * scale), f = fract(p * scale) - .5;
  float h = hash(cell);
  vec2 shift = vec2(hash(cell + 3.7), hash(cell + 9.2)) - .5;
  float glow = smoothstep(.09, .0, length(f - shift * .7));
  return step(1. - amount, h) * glow * (.55 + .45 * sin(time * (.6 + h) + h * 60.));
}

vec3 day(vec2 p, float w) {
  vec2 sun = vec2(w * .85, w < 1. ? .885 : .75);
  vec3 c = mix(vec3(1., .87, .70), vec3(.74, .87, .95), smoothstep(.14, .56, p.y));
  c = mix(c, vec3(.42, .67, .88), smoothstep(.45, 1.05, p.y));
  float d = distance(p, sun);
  c += vec3(1., .62, .28) * .30 * exp(-d * 4.6);
  vec2 q = vec2(p.x * 1.25 - time * .012, p.y * 3.1);
  float shape = fbm(q + fbm(q * 1.4 + time * .01) * .7);
  float cloud = smoothstep(.47, .80, shape) * smoothstep(.24, .5, p.y);
  float shade = fbm(q + vec2(.16, -.22));
  vec3 lit = mix(vec3(1., .985, .965), vec3(.80, .86, .92), smoothstep(.42, .76, shade));
  lit += vec3(.12, .05, .0) * exp(-d * 3.);
  c = mix(c, lit, cloud * .92);
  vec2 v = p - sun;
  float angle = atan(v.y, v.x);
  float ray = noise(vec2(angle * 9., time * .06)) * noise(vec2(angle * 23. + 4., time * .09));
  c += vec3(1., .82, .55) * ray * .34 * exp(-d * 1.5) * smoothstep(.02, .2, d);
  float r = w < 1. ? .032 : .046;
  c = mix(c, vec3(1., .97, .86), smoothstep(r + .012, r, d));
  c += vec3(1., .78, .42) * .35 * exp(-max(d - r, 0.) * 14.);
  return min(c, 1.);
}
vec3 night(vec2 p, float w) {
  vec2 moon = vec2(w * .82, w < 1. ? .885 : .76);
  vec3 c = mix(vec3(.17, .29, .43), vec3(.035, .078, .155), smoothstep(.12, .62, p.y));
  c = mix(c, vec3(.012, .028, .068), smoothstep(.5, 1.05, p.y));
  float band = exp(-pow((p.y - .38 - p.x * .3) * 4.2, 2.));
  c += vec3(.10, .13, .21) * band * fbm(p * 5.) * 1.3;
  float s = stars(p, 34., .13) + stars(p + 4., 68., .10) * .6 + stars(p + 9., 120., .1 + band * .3) * .5;
  c += vec3(.86, .93, 1.) * s * smoothstep(.2, .6, p.y);
  vec2 v = p - moon;
  float d = length(v), r = w < 1. ? .036 : .06;
  c += vec3(.42, .58, .80) * (.42 * exp(-d * 5.5) + .22 * exp(-d * 1.7));
  float sea = smoothstep(.42, .68, fbm(v * 26. + 3.));
  vec3 disk = mix(vec3(.99, .97, .90), vec3(.74, .76, .78), sea * .6);
  c = mix(c, disk, smoothstep(r, r - .004, d));
  vec2 q = vec2(p.x * 1.1 - time * .014, p.y * 3.8);
  float cloud = smoothstep(.46, .86, fbm(q + fbm(q * 1.3) * .8)) * smoothstep(.95, .3, p.y);
  c = mix(c, vec3(.10, .17, .27) + vec3(.40, .50, .62) * exp(-d * 2.8), cloud * .72);
  return c;
}
// Curtains hang from a folded line and fade upward.
vec4 curtain(vec2 p, float seed, float base) {
  float fold = fbm(vec2(p.x * 1.15 + seed, time * .035 + seed)) - .5;
  float line = base + fold * .62;
  float h = p.y - line;
  float pleat = noise(vec2((p.x + fold * 1.4) * 17. + seed, time * .16));
  float fine = noise(vec2((p.x + fold * 1.4) * 62. + seed, time * .3));
  float beam = pow(pleat, 1.4) * (.55 + .7 * fine);
  float body = smoothstep(-.025, .03, h) * exp(-max(h, 0.) * (3.2 + 2.6 * pleat));
  return vec4(h, beam * body, body, pleat);
}
vec3 aurora(vec2 p, float w) {
  vec3 c = mix(vec3(.075, .085, .20), vec3(.022, .028, .075), smoothstep(.0, .7, p.y));
  c += vec3(.8, .87, 1.) * (stars(p, 38., .2) + stars(p + 7., 90., .15) * .5);
  for (int i = 0; i < 3; i++) {
    float n = float(i);
    vec4 k = curtain(p + vec2(n * .37, 0.), n * 5.3, .34 + n * .15);
    vec3 tint = mix(vec3(.20, .92, .80), vec3(.36, .42, 1.), smoothstep(.0, .22, k.x));
    tint = mix(tint, vec3(.86, .36, .95), smoothstep(.16, .5, k.x));
    c += tint * k.y * (.82 - n * .17) + tint * k.z * .07;
  }
  return c;
}
vec3 dawn(vec2 p, float w) {
  vec3 c = mix(vec3(1., .955, .965), vec3(.90, .935, 1.), smoothstep(.0, .9, p.y));
  for (int i = 0; i < 3; i++) {
    float n = float(i);
    vec4 k = curtain(p + vec2(n * .41 + .2, 0.), n * 4.1 + 2., .22 + n * .2);
    vec3 tint = mix(vec3(.38, .80, .86), vec3(.50, .55, .98), smoothstep(.0, .2, k.x));
    tint = mix(tint, vec3(.93, .58, .88), smoothstep(.14, .46, k.x));
    c = mix(c, tint, min(.5, k.y * .62 + k.z * .13));
  }
  return c;
}
void main() {
  vec2 p = gl_FragCoord.xy / size.y + look * .012;
  float w = size.x / size.y;
  vec3 c = vec3(0.);
  if (mixing.x > .001) c += mixing.x * day(p, w);
  if (mixing.y > .001) c += mixing.y * night(p, w);
  if (mixing.z > .001) c += mixing.z * aurora(p, w);
  if (mixing.w > .001) c += mixing.w * dawn(p, w);
  c += (hash(gl_FragCoord.xy + fract(time)) - .5) / 90.;
  gl_FragColor = vec4(c, 1.);
}`;
  function start(gl) {
    const program = gl.createProgram();
    for (const [type, source] of [
      [gl.VERTEX_SHADER, vertex],
      [gl.FRAGMENT_SHADER, fragment],
    ]) {
      const shader = gl.createShader(type);
      gl.shaderSource(shader, source);
      gl.compileShader(shader);
      gl.attachShader(program, shader);
    }
    gl.linkProgram(program);
    if (!gl.getProgramParameter(program, gl.LINK_STATUS)) return null;
    gl.useProgram(program);
    gl.bindBuffer(gl.ARRAY_BUFFER, gl.createBuffer());
    gl.bufferData(
      gl.ARRAY_BUFFER,
      new Float32Array([-1, -1, 3, -1, -1, 3]),
      gl.STATIC_DRAW,
    );
    gl.enableVertexAttribArray(0);
    gl.bindAttribLocation(program, 0, "a");
    gl.vertexAttribPointer(
      gl.getAttribLocation(program, "a"),
      2,
      gl.FLOAT,
      false,
      0,
      0,
    );
    const at = (name) => gl.getUniformLocation(program, name);
    return {
      size: at("size"),
      time: at("time"),
      mixing: at("mixing"),
      look: at("look"),
    };
  }
  function random(seed) {
    return () => (seed = (seed * 16807) % 2147483647) / 2147483647;
  }
  // Overlapping circles read as a canopy once they share one fill.
  function canopy(seed, count, y, size) {
    const next = random(seed);
    let path = "";
    for (let i = 0; i < count; i++) {
      const r = size * (0.55 + next() * 0.75);
      const x = (i / (count - 1)) * 1720 - 60 + (next() - 0.5) * size;
      const cy = y - next() * size * 0.7;
      path += `M${(x - r).toFixed(1)} ${cy.toFixed(1)}a${r.toFixed(1)} ${r.toFixed(1)} 0 1 0 ${(2 * r).toFixed(1)} 0a${r.toFixed(1)} ${r.toFixed(1)} 0 1 0 ${(-2 * r).toFixed(1)} 0`;
    }
    return path;
  }
  function tree(x, ground, scale, seed) {
    const next = random(seed);
    const leaves = [];
    for (let i = 0; i < 26; i++) {
      const a = next() * Math.PI * 2,
        d = Math.sqrt(next());
      leaves.push([
        x + Math.cos(a) * d * 96 * scale,
        ground - 150 * scale + Math.sin(a) * d * 38 * scale,
        (15 + next() * 19) * scale,
      ]);
    }
    return { x, ground, scale, leaves };
  }
  const far = canopy(77, 58, 214, 26);
  const middle = canopy(4021, 46, 262, 28);
  const trees = [
    tree(505, 318, 1.12, 91),
    tree(1395, 322, 1.3, 5077),
    tree(60, 326, 1.4, 640),
  ];
  const windows = Array.from({ length: 3 * 18 }, (_, i) => ({
    x: 700 + (i % 18) * 30 + (i % 18 > 8 ? 70 : 0),
    y: 158 + Math.floor(i / 18) * 34,
    lit: [2, 3, 7, 12, 16, 20, 21, 25, 29, 33, 38, 39, 44, 50].includes(i),
  }));
  const land = `<svg
      class="land"
      viewBox="0 0 1600 340"
      preserveAspectRatio="xMidYMax slice"
      aria-hidden="true"
    >
      <g class="farLand">
        <path d="${far}" />
        <rect x="-60" y="212" width="1720" height="140" />
      </g>
      <g class="school">
        <path
          class="roof"
          d="M684 146 700 126H956V146zM1024 146V126H1290L1306 146z"
        />
        <rect class="wall" x="692" y="146" width="606" height="130" />
        <rect class="hall" x="950" y="108" width="80" height="168" />
        <path class="roof" d="M940 110 990 78 1040 110z" />
        <circle class="clock" cx="990" cy="128" r="10" />
        <path class="hands" d="M990 128V121M990 128H995" />
        ${[180, 214, 248]
          .map(
            (y) => `
          <path class="rail" d="M692 ${y}H950M1030 ${y}H1298" />`,
          )
          .join("")}
        ${windows
          .map(
            (w) => `
          <rect
            class="${w.lit ? "window lit" : "window"}"
            x="${w.x}"
            y="${w.y}"
            width="16"
            height="17"
          />`,
          )
          .join("")}
        <path class="door" d="M974 276V238a16 16 0 0 1 32 0V276z" />
      </g>
      <g class="middleLand">
        <path d="${middle}" />
        <rect x="-60" y="260" width="1720" height="100" />
      </g>
      <g class="flag">
        <path class="pole" d="M850 300V96" />
        <path
          class="cloth"
          d="M851 98Q866 92 881 98T911 98V118Q896 124 881 118T851 118z"
        >
          <animate
            attributeName="d"
            dur="3.6s"
            repeatCount="indefinite"
            values="M851 98Q866 92 881 98T911 98V118Q896 124 881 118T851 118z;M851 98Q866 104 881 98T909 96V116Q896 112 881 118T851 118z;M851 98Q866 92 881 98T911 98V118Q896 124 881 118T851 118z"
          />
        </path>
        <path
          class="star"
          d="m880 102 1.6 4.3 4.6.2-3.6 2.8 1.3 4.4-3.9-2.6-3.8 2.6 1.2-4.4-3.6-2.8 4.6-.2z"
        />
      </g>
      <g class="nearLand">
        ${trees
          .map(
            (t) => `
          <g>
            <path
              d="M${t.x - 7 * t.scale} ${t.ground + 20}Q${t.x - 2} ${t.ground - 60 * t.scale} ${t.x - 34 * t.scale} ${t.ground - 128 * t.scale}L${t.x} ${t.ground - 84 * t.scale}L${t.x + 40 * t.scale} ${t.ground - 134 * t.scale}Q${t.x + 6} ${t.ground - 58 * t.scale} ${t.x + 9 * t.scale} ${t.ground + 20}z"
            />
            ${t.leaves
              .map(
                ([x, y, r]) => `
              <circle cx="${x}" cy="${y}" r="${r}" />`,
              )
              .join("")}
            ${t.leaves
              .slice(0, 17)
              .map(
                ([x, y, r]) => `
              <ellipse
                class="blossom"
                cx="${x + r * 0.2}"
                cy="${y - r * 0.45}"
                rx="${r * 0.62}"
                ry="${r * 0.3}"
              />`,
              )
              .join("")}
          </g>`,
          )
          .join("")}
        <path d="M-60 312Q400 292 800 304T1660 298V360H-60z" />
      </g>
    </svg>`;
  // The sky and schoolyard hold still while people read.
  function createSky(host, first) {
    const box = document.createElement("div");
    box.className = "scene";
    box.innerHTML = `<canvas></canvas>${land}<div class="sceneVeil"></div>`;
    host.append(box);
    const root = { current: box };
    const canvas = { current: box.querySelector("canvas") };
    const target = { current: first };
    const wake = { current: () => {} };
    const setFlat = (on) => box.classList.toggle("flat", on);
    const run = () => {
      const el = canvas.current;
      const gl = el.getContext("webgl", {
        antialias: false,
        alpha: false,
        powerPreference: "low-power",
      });
      const uniforms = gl && start(gl);
      if (!gl || !uniforms) {
        setFlat(true);
        return;
      }
      const still = matchMedia("(prefers-reduced-motion: reduce)");
      const weights = skies.map((s) => (s.id === target.current.scene ? 1 : 0));
      let frame = 0,
        previous = 0,
        clock = 40,
        slow = 0,
        frozen = false;
      const look = [0, 0],
        aim = [0, 0];
      function resize() {
        const ratio = Math.min(1, 1100 / innerWidth);
        el.width = Math.max(1, Math.round(el.clientWidth * ratio));
        el.height = Math.max(1, Math.round(el.clientHeight * ratio));
        gl.viewport(0, 0, el.width, el.height);
        wake.current();
      }
      function draw(now) {
        frame = 0;
        const gap = previous ? now - previous : 33;
        if (gap < 30) {
          frame = requestAnimationFrame(draw);
          return;
        }
        previous = now;
        // Weak graphics hardware gets a still sky instead of a stuttering page.
        if (gap > 110 && gap < 2000) slow++;
        else slow = Math.max(0, slow - 0.2);
        if (slow > 8) frozen = true;
        const seconds = Math.min(gap, 60) / 1000;
        const quiet = still.matches || frozen;
        if (!quiet) clock += seconds;
        let settled = true;
        skies.forEach((s, i) => {
          const goal = s.id === target.current.scene ? 1 : 0;
          const step = quiet ? 1 : seconds / 0.9;
          weights[i] += Math.max(-step, Math.min(step, goal - weights[i]));
          if (weights[i] !== goal) settled = false;
        });
        look.forEach((value, i) => (look[i] += (aim[i] - value) * 0.07));
        if (!quiet) {
          root.current?.style.setProperty("--lookX", look[0].toFixed(4));
          root.current?.style.setProperty("--lookY", look[1].toFixed(4));
        }
        gl.uniform2f(uniforms.size, el.width, el.height);
        gl.uniform1f(uniforms.time, clock);
        gl.uniform4f(
          uniforms.mixing,
          weights[0],
          weights[1],
          weights[2],
          weights[3],
        );
        gl.uniform2f(uniforms.look, look[0], look[1]);
        gl.drawArrays(gl.TRIANGLES, 0, 3);
        if (!document.hidden && (!settled || (!quiet && !target.current.calm)))
          frame = requestAnimationFrame(draw);
      }
      wake.current = () => {
        if (frame) return;
        previous = 0;
        frame = requestAnimationFrame(draw);
      };
      const move = (e) => {
        if (e.pointerType !== "mouse") return;
        aim[0] = (e.clientX / innerWidth) * 2 - 1;
        aim[1] = 1 - (e.clientY / innerHeight) * 2;
      };
      const lost = (e) => {
        e.preventDefault();
        cancelAnimationFrame(frame);
        wake.current = () => {};
        setFlat(true);
      };
      const visible = () => wake.current();
      const observer = new ResizeObserver(resize);
      observer.observe(el);
      addEventListener("pointermove", move);
      el.addEventListener("webglcontextlost", lost);
      document.addEventListener("visibilitychange", visible);
      still.addEventListener("change", visible);
      return () => {
        wake.current = () => {};
        cancelAnimationFrame(frame);
        observer.disconnect();
        removeEventListener("pointermove", move);
        el.removeEventListener("webglcontextlost", lost);
        document.removeEventListener("visibilitychange", visible);
        still.removeEventListener("change", visible);
      };
    };
    const stop = run();
    return {
      update(next) {
        target.current = next;
        box.classList.toggle("calm", next.calm);
        wake.current();
      },
      remove() {
        stop?.();
        box.remove();
      },
    };
  }
  // Curved filaments projected onto a softly lit sphere.
  function startHalo(node) {
    const canvas = { current: node };
    const run = () => {
      const el = canvas.current;
      const ctx = el.getContext("2d");
      if (!ctx) return;
      const motion = matchMedia("(prefers-reduced-motion: reduce)");
      let frame = 0,
        previous = -50;
      const size = 320;
      el.width = el.height = size * 2;
      ctx.scale(size / 100, size / 100);
      ctx.translate(100, 100);
      const gradient = ctx.createLinearGradient(-65, -26, 65, 26);
      ["#61fbff", "#3b8aff", "#8f72ff", "#ff89ef"].forEach((c, i) =>
        gradient.addColorStop(i / 3, c),
      );
      const glow = ctx.createRadialGradient(0, 0, 12, 0, 0, 100);
      glow.addColorStop(0, "#6577ff35");
      glow.addColorStop(0.6, "#5141ff42");
      glow.addColorStop(1, "#536eff00");
      function draw(now) {
        cancelAnimationFrame(frame);
        if (!motion.matches && !document.hidden)
          frame = requestAnimationFrame(draw);
        if (!motion.matches && now - previous < 33) return;
        previous = now;
        const t = motion.matches ? 0 : now * 0.00065;
        const c = ctx;
        c.clearRect(-100, -100, 200, 200);
        c.fillStyle = glow;
        c.fillRect(-100, -100, 200, 200);
        c.strokeStyle = gradient;
        c.globalCompositeOperation = "lighter";
        const count = 46;
        for (let i = 0; i < count; i++) {
          const f = i / count,
            m = f * 2 * Math.PI;
          c.globalAlpha = 0.23 + 0.22 * Math.cos(m + t) ** 2;
          c.lineWidth = 0.62;
          c.beginPath();
          for (let j = 0; j <= 128; j++) {
            const a = (j * Math.PI) / 64;
            const radius =
              53 +
              9 * Math.sin(3 * a + t + m) +
              5 * Math.cos(2 * a - 1.2 * t + m) +
              4 * Math.sin(a * 4 + t * 1.4 - m);
            const x = radius * Math.cos(a),
              y = radius * Math.sin(a);
            c.lineTo(x, y + 7 * Math.sin(2 * a + m - t));
          }
          c.closePath();
          c.stroke();
        }
        c.globalAlpha = 1;
        c.globalCompositeOperation = "source-over";
      }
      const restart = () => {
        previous = -50;
        draw(performance.now());
      };
      restart();
      motion.addEventListener("change", restart);
      document.addEventListener("visibilitychange", restart);
      return () => {
        cancelAnimationFrame(frame);
        motion.removeEventListener("change", restart);
        document.removeEventListener("visibilitychange", restart);
      };
    };
    return run();
  }
  const triangle = `attribute vec2 a; void main() { gl_Position = vec4(a, 0., 1.); }`;
  // A cloud of colored powder thrown out from one point, lit from its center.
  const cloud = `
precision highp float;
uniform vec2 size, origin;
uniform float age, drift, dim, pulse;

float hash(vec2 p) {
  p = fract(p * vec2(123.34, 456.21));
  p += dot(p, p + 45.32);
  return fract(p.x * p.y);
}
float noise(vec2 p) {
  vec2 i = floor(p), f = fract(p);
  f = f * f * (3. - 2. * f);
  return mix(mix(hash(i), hash(i + vec2(1, 0)), f.x),
             mix(hash(i + vec2(0, 1)), hash(i + vec2(1, 1)), f.x), f.y);
}
float fbm(vec2 p) {
  float v = 0., a = .5;
  for (int i = 0; i < 5; i++) {
    v += a * noise(p);
    p = mat2(1.6, 1.2, -1.2, 1.6) * p + 7.1;
    a *= .5;
  }
  return v;
}
vec3 powder(float h) {
  h = fract(h) * 5.;
  vec3 a = vec3(1., .77, .04), b = vec3(1., .30, .06), c = vec3(.98, .05, .36),
       d = vec3(.30, .13, .95), e = vec3(.0, .66, .88);
  vec3 r = mix(a, b, smoothstep(.2, .8, h));
  r = mix(r, c, smoothstep(1.2, 1.8, h));
  r = mix(r, d, smoothstep(2.2, 2.8, h));
  r = mix(r, e, smoothstep(3.2, 3.8, h));
  return mix(r, a, smoothstep(4.5, 5., h));
}
void main() {
  vec2 p = (gl_FragCoord.xy - origin * size) / size.y;
  p.x *= .82;
  float r = length(p) + 1e-4;
  vec2 d = p / r;
  float front = age < 0. ? 0. : .92 * (1. - exp(-age * 2.3)) + .012 * min(age, 14.);
  vec3 c = vec3(.012, .008, .02);
  if (front > .001) {
    vec2 q = p / (.22 + front);
    vec2 warp = vec2(fbm(q * 2.6 + drift), fbm(q * 2.6 + 9.4 - drift)) - .5;
    // Jets of different length give the burst its ragged outline.
    float jet = .42 + 1.05 * pow(noise(d * 2.7 + 4.), 1.5) + .35 * noise(d * 8.);
    vec2 s = q * 3.4 + warp * 2.1 - d * drift * 1.4;
    float n = fbm(s);
    float inner = fbm(s - d * .24 + vec2(.04, -.1));
    float body = smoothstep(1.04, .28, r / (front * jet) + (.5 - n) * 1.25);
    float light = clamp(.52 + (n - inner) * 3.1, .06, 1.35);
    float hue = atan(d.y, d.x) / 6.28318 + .12 + warp.x * .55 + (n - .5) * .22;
    // Grains fly outward, so the finest texture runs along the rays.
    light *= .72 + .56 * noise(d * 34. + q * 5.) * (.6 + .8 * noise(d * 90. + q * 16.));
    // Shadows turn warmer instead of muddy.
    vec3 tint = pow(powder(hue), vec3(1. + .9 * clamp(1. - light, 0., 1.)));
    vec3 lit = tint * light * (.62 + .85 * exp(-r * 2.4));
    lit += tint * tint * pow(max(light - .7, 0.), 2.) * 1.6;
    c = mix(c, lit, body);
    float heat = exp(-age * 1.7);
    c += vec3(1., .82, .55) * exp(-r * (4. + 9. * (1. - heat))) * (.42 + 2.3 * heat);
    c += vec3(1., .93, .82) * .75 * exp(-age * 9.);
  }
  // Lens streak just before and after the detonation.
  float spark = age < 0. ? smoothstep(-.5, 0., age) : exp(-age * 2.2);
  c += vec3(.55, .8, 1.) * spark * exp(-abs(p.y) * 150.) * exp(-abs(p.x) * 1.5);
  c += vec3(1.) * spark * exp(-r * 60.);
  // Keep the lower part of the frame dark enough for the text on it.
  c *= mix(1., .16, smoothstep(-.06, -.46, p.y) * smoothstep(.0, 1.2, age));
  c *= dim;
  if (pulse >= 0.) {
    vec2 o = (gl_FragCoord.xy - vec2(.5, .08) * size) / size.y;
    float ring = length(o) - pulse * 1.7;
    float edge = exp(-abs(ring) * 26.) + .35 * exp(-max(-ring, 0.) * 5.) * step(ring, 0.);
    c += powder(atan(o.y, o.x) / 3.14159 + .1) * edge * .75 * exp(-pulse * 2.5);
  }
  c += (hash(gl_FragCoord.xy + fract(drift * 91.)) - .5) / 28.;
  gl_FragColor = vec4(c, 1.);
}`;
  // Every spark follows a fixed path, so the graphics card can place them all.
  const sparkVertex = `
attribute vec4 seed;
attribute float tail;
uniform vec2 size, origin;
uniform float age, power, dots;
varying vec4 tint;
void main() {
  float t = age - tail * (.018 + .05 * seed.y);
  float life = .7 + seed.z * 2.6;
  float a = seed.x * 6.28318;
  float speed = (.35 + 3.4 * seed.y * seed.y) * power;
  float reach = speed * (1. - exp(-2.1 * max(t, 0.))) / 2.1;
  vec2 p = vec2(cos(a), sin(a)) * reach;
  p.y -= .11 * t * t * (1. - dots * .8);
  p += dots * .02 * vec2(sin(t * 1.3 + seed.w * 40.), cos(t + seed.x * 40.));
  float on = step(0., t) * pow(clamp(1. - age / (life * (1. + dots * 2.2)), 0., 1.), 1.3);
  vec3 hot = mix(vec3(1., .55, .12), vec3(1., .2, .45), step(.62, seed.w));
  hot = mix(hot, vec3(.3, .85, 1.), step(.86, seed.w));
  hot = mix(vec3(1., .95, .82), hot, clamp(age * 1.1, 0., 1.));
  tint = vec4(hot * on * (1. - tail), 1.);
  gl_Position = vec4((origin + p * vec2(size.y / size.x, 1.)) * 2. - 1., 0., 1.);
  gl_PointSize = (1.5 + 5. * seed.z * seed.z) * size.y / 900.;
}`;
  const sparkFragment = `
precision highp float;
uniform float dots;
varying vec4 tint;
void main() {
  float k = dots > .5 ? smoothstep(.5, .1, length(gl_PointCoord - .5)) : 1.;
  gl_FragColor = vec4(tint.rgb * k, 0.);
}`;
  function build(gl, vertex, fragment, names) {
    const program = gl.createProgram();
    for (const [type, source] of [
      [gl.VERTEX_SHADER, vertex],
      [gl.FRAGMENT_SHADER, fragment],
    ]) {
      const shader = gl.createShader(type);
      gl.shaderSource(shader, source);
      gl.compileShader(shader);
      gl.attachShader(program, shader);
    }
    gl.linkProgram(program);
    if (!gl.getProgramParameter(program, gl.LINK_STATUS)) return null;
    gl.useProgram(program);
    const at = {};
    for (const name of names) at[name] = gl.getUniformLocation(program, name);
    return { program, at };
  }
  const streaks = 1500;
  const embers = 420;
  function seeds() {
    const data = [];
    for (let i = 0; i < streaks + embers; i++) {
      const seed = [0, 0, 0, 0].map(() => Math.random());
      data.push(...seed, 0);
      if (i < streaks) data.push(...seed, 1);
    }
    return new Float32Array(data);
  }
  // The fuse burns for this long before the blast. blast.css uses the same delay.
  const fuse = 0.5;
  const center = [0.5, 0.67];
  // The cloud sits behind the page. Sparks fly in front of it.
  function createBlast(host, first) {
    const stage = document.createElement("div");
    stage.className = "blastStage";
    stage.append(document.createElement("canvas"));
    const sparksCanvas = document.createElement("canvas");
    sparksCanvas.className = "blastSparks";
    host.append(stage, sparksCanvas);
    const idle = { blast() {}, skip() {}, ring() {}, sparks() {}, wake() {} };
    const back = { current: stage.firstChild };
    const front = { current: sparksCanvas };
    const state = { current: first };
    const act = { current: idle };
    const setFlat = (on) => stage.classList.toggle("flat", on);
    const run = () => {
      const a = back.current,
        b = front.current;
      const gl = a.getContext("webgl", { antialias: false, alpha: false });
      const fx = b.getContext("webgl", { antialias: true, alpha: true });
      const smoke =
        gl &&
        build(gl, triangle, cloud, [
          "size",
          "origin",
          "age",
          "drift",
          "dim",
          "pulse",
        ]);
      const spark =
        fx &&
        build(fx, sparkVertex, sparkFragment, [
          "size",
          "origin",
          "age",
          "power",
          "dots",
        ]);
      if (!gl || !fx || !smoke || !spark) {
        setFlat(true);
        return;
      }
      gl.bindBuffer(gl.ARRAY_BUFFER, gl.createBuffer());
      gl.bufferData(
        gl.ARRAY_BUFFER,
        new Float32Array([-1, -1, 3, -1, -1, 3]),
        gl.STATIC_DRAW,
      );
      const corner = gl.getAttribLocation(smoke.program, "a");
      gl.enableVertexAttribArray(corner);
      gl.vertexAttribPointer(corner, 2, gl.FLOAT, false, 0, 0);
      fx.bindBuffer(fx.ARRAY_BUFFER, fx.createBuffer());
      fx.bufferData(fx.ARRAY_BUFFER, seeds(), fx.STATIC_DRAW);
      const seed = fx.getAttribLocation(spark.program, "seed");
      const tail = fx.getAttribLocation(spark.program, "tail");
      fx.enableVertexAttribArray(seed);
      fx.enableVertexAttribArray(tail);
      fx.vertexAttribPointer(seed, 4, fx.FLOAT, false, 20, 0);
      fx.vertexAttribPointer(tail, 1, fx.FLOAT, false, 20, 16);
      fx.enable(fx.BLEND);
      fx.blendFunc(fx.ONE, fx.ONE);
      const still = matchMedia("(prefers-reduced-motion: reduce)");
      const settled = 30;
      let frame = 0,
        previous = 0,
        slow = 0,
        frozen = false,
        drift = 0,
        age = state.current.calm ? settled : -fuse,
        dim = state.current.calm ? 0.2 : 1,
        pulse = -1,
        shot = { age: age, power: 1, x: center[0], y: center[1] };
      function resize() {
        const ratio = Math.min(1, 900 / Math.max(1, a.clientWidth));
        a.width = Math.max(1, Math.round(a.clientWidth * ratio));
        a.height = Math.max(1, Math.round(a.clientHeight * ratio));
        b.width = Math.max(1, b.clientWidth);
        b.height = Math.max(1, b.clientHeight);
        gl.viewport(0, 0, a.width, a.height);
        fx.viewport(0, 0, b.width, b.height);
        act.current.wake();
      }
      function draw(now) {
        frame = 0;
        const gap = previous ? now - previous : 16;
        // Full frame rate only while something is flying.
        const rush = age < 4 || pulse >= 0 || shot.age < 3;
        if (!rush && gap < 30) {
          frame = requestAnimationFrame(draw);
          return;
        }
        previous = now;
        // Weak graphics hardware gets a still picture instead of a stuttering page.
        if (gap > 110 && gap < 2000) slow++;
        else slow = Math.max(0, slow - 0.2);
        if (slow > 8) frozen = true;
        const quiet = still.matches || frozen;
        // Long steps are allowed here so the blast keeps time with the title.
        const seconds = Math.min(gap, 400) / 1000;
        const goal = !state.current.calm
          ? 1
          : state.current.thinking
            ? 0.42
            : 0.2;
        if (quiet) {
          age = shot.age = settled;
          pulse = -1;
          dim = goal;
        } else {
          age = Math.min(settled, age + seconds);
          shot.age = Math.min(settled, shot.age + seconds);
          drift += seconds * (state.current.thinking ? 0.09 : 0.016);
          if (pulse >= 0) pulse = pulse > 2.2 ? -1 : pulse + seconds;
          dim += (goal - dim) * Math.min(1, seconds * 2.4);
          if (Math.abs(goal - dim) < 0.004) dim = goal;
        }
        const s = smoke.at;
        gl.uniform2f(s.size, a.width, a.height);
        gl.uniform2f(s.origin, center[0], center[1]);
        gl.uniform1f(s.age, age);
        gl.uniform1f(s.drift, drift);
        gl.uniform1f(s.dim, dim);
        gl.uniform1f(s.pulse, pulse);
        gl.drawArrays(gl.TRIANGLES, 0, 3);
        const f = spark.at;
        fx.clearColor(0, 0, 0, 0);
        fx.clear(fx.COLOR_BUFFER_BIT);
        if (shot.age < 12) {
          fx.uniform2f(f.size, b.width, b.height);
          fx.uniform2f(f.origin, shot.x, shot.y);
          fx.uniform1f(f.age, shot.age);
          fx.uniform1f(f.power, shot.power);
          fx.uniform1f(f.dots, 0);
          fx.drawArrays(fx.LINES, 0, streaks * 2);
          fx.uniform1f(f.dots, 1);
          fx.drawArrays(fx.POINTS, streaks * 2, embers);
        }
        const resting =
          state.current.calm &&
          !state.current.thinking &&
          dim === goal &&
          pulse < 0 &&
          shot.age >= 12;
        if (!document.hidden && !quiet && !resting)
          frame = requestAnimationFrame(draw);
      }
      const wake = () => {
        if (frame) return;
        previous = 0;
        frame = requestAnimationFrame(draw);
      };
      act.current = {
        wake,
        blast() {
          age = -fuse;
          dim = 1;
          shot = { age: -fuse, power: 1, x: center[0], y: center[1] };
        },
        skip() {
          // Opening a saved chat should not have fireworks over its text.
          age = Math.max(age, 2.5);
          shot.age = settled;
        },
        ring() {
          // A quick question skips whatever is left of the opening.
          age = Math.max(age, 2.5);
          pulse = 0;
          shot = { age: 0, power: 0.55, x: 0.5, y: 0.08 };
        },
        sparks() {
          shot = { age: 0, power: 0.3, x: 0.5, y: 0.08 };
        },
      };
      const lost = (e) => {
        e.preventDefault();
        cancelAnimationFrame(frame);
        act.current = idle;
        setFlat(true);
      };
      const observer = new ResizeObserver(resize);
      observer.observe(a);
      a.addEventListener("webglcontextlost", lost);
      b.addEventListener("webglcontextlost", lost);
      document.addEventListener("visibilitychange", wake);
      still.addEventListener("change", wake);
      return () => {
        act.current = idle;
        cancelAnimationFrame(frame);
        observer.disconnect();
        a.removeEventListener("webglcontextlost", lost);
        b.removeEventListener("webglcontextlost", lost);
        document.removeEventListener("visibilitychange", wake);
        still.removeEventListener("change", wake);
      };
    };
    const stop = run();
    return {
      update(next) {
        const before = state.current;
        state.current = next;
        stage.classList.toggle("calm", next.calm);
        if (before.calm && !next.calm) act.current.blast();
        if (!before.calm && next.calm && !next.thinking) act.current.skip();
        if (!before.thinking && next.thinking) act.current.ring();
        if (before.thinking && !next.thinking && next.calm)
          act.current.sparks();
        act.current.wake();
      },
      remove() {
        stop?.();
        stage.remove();
        sparksCanvas.remove();
      },
    };
  }
  // "paper" has no background. The four skies share one canvas and cross-fade.
  window.createBackdrop = (host) => {
    let kind = "",
      current = null,
      haloNode = null,
      stopHalo = null;
    return (next) => {
      const wanted =
        next.scene === "blast" ? "blast" : next.scene === "paper" ? "" : "sky";
      if (wanted !== kind) {
        current?.remove();
        kind = wanted;
        current = !kind
          ? null
          : kind === "blast"
            ? createBlast(host, next)
            : createSky(host, next);
      }
      current?.update(next);
      const node = ["aurora", "dawn"].includes(next.scene)
        ? document.querySelector(".halo")
        : null;
      if (node !== haloNode) {
        stopHalo?.();
        haloNode = node;
        stopHalo = node && startHalo(node);
      }
    };
  };
})();
