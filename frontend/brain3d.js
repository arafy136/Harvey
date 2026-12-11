/* Harvey's AI core: a holographic 3D brain drawn as a rotating point cloud on a canvas.
 *
 * The shape is built once from a sphere of points, sculpted into two hemispheres with a midline gap,
 * frontal / temporal / occipital lobes, a lateral fissure, a cerebellum with fine folds and a brainstem.
 * The folds (gyri) are contour lines of 3D noise on the surface. Each frame rotates the cloud, projects
 * it with perspective, and draws front points brighter, with a rim glow, a soft bloom and a scan band.
 * Pauses when hidden; one still frame for people who prefer reduced motion. No libraries.
 */
(() => {
  const TAU = Math.PI * 2;
  const still = window.matchMedia("(prefers-reduced-motion: reduce)");

  // ---- small deterministic noise
  let seed = 7;
  const rand = () => { seed = (seed * 16807) % 2147483647; return seed / 2147483647; };
  const perm = Array.from({ length: 512 }, () => Math.floor(rand() * 256));
  const hash = (x, y, z) => perm[(perm[(perm[x & 255] + y) & 255] + z) & 255] / 255;
  const fade = (t) => t * t * (3 - 2 * t);
  function noise(x, y, z) {
    const xi = Math.floor(x), yi = Math.floor(y), zi = Math.floor(z);
    const xf = fade(x - xi), yf = fade(y - yi), zf = fade(z - zi);
    const lerp = (a, b, t) => a + (b - a) * t;
    const c = (dx, dy, dz) => hash(xi + dx, yi + dy, zi + dz);
    return lerp(
      lerp(lerp(c(0, 0, 0), c(1, 0, 0), xf), lerp(c(0, 1, 0), c(1, 1, 0), xf), yf),
      lerp(lerp(c(0, 0, 1), c(1, 0, 1), xf), lerp(c(0, 1, 1), c(1, 1, 1), xf), yf), zf);
  }
  const fbm = (x, y, z) => noise(x, y, z) * 0.65 + noise(x * 2.1, y * 2.1, z * 2.1) * 0.35;
  const bump = (dx, dy, dz, s) => Math.exp(-(dx * dx + dy * dy + dz * dz) / (s * s));

  // ---- build the brain once: points with position, normal and brightness
  // Side profile of the cerebrum: radius by angle (0 = front, 90 = top, 180 = back, -90 = bottom).
  const PROFILE = [[-180, 1.0], [-150, 0.86], [-125, 0.6], [-100, 0.5], [-75, 0.62], [-50, 0.86], [-30, 0.9],
                   [-12, 0.97], [10, 1.0], [40, 1.04], [70, 1.0], [100, 0.98], [130, 1.0], [160, 1.02], [180, 1.0]];
  function profile(theta) {
    const deg = theta * 180 / Math.PI;
    for (let i = 1; i < PROFILE.length; i += 1) {
      const [a0, r0] = PROFILE[i - 1], [a1, r1] = PROFILE[i];
      if (deg <= a1) { const t = (deg - a0) / (a1 - a0); return r0 + (r1 - r0) * (1 - Math.cos(t * Math.PI)) / 2; }
    }
    return 1;
  }
  const SX = 1.0, SY = 0.78;
  function cerebrumRadius(dx, dy, dz) {
    const theta = Math.atan2(dy, dx);
    let r = profile(theta);
    // hemispheres are narrower at the front and back poles, widest over the temporal lobes
    const widthLimit = 0.78 + 0.1 * bump(dx + 0.05, dy + 0.35, 0, 0.6);
    return { r, w: widthLimit };
  }
  function insideCerebrum(x, y, z) {
    const len = Math.hypot(x / SX, y / SY, z / 0.8) || 1e-6;
    const dx = x / SX / len, dy = y / SY / len, dz = z / 0.8 / len;
    const { r } = cerebrumRadius(dx, dy, dz);
    return len < r * 0.98;
  }

  function buildBrain() {
    const points = [];
    const add = (x, y, z, nx, ny, nz, light) => points.push({ x, y, z, nx, ny, nz, light });

    // Cerebrum: x = front(+)/back(-), y = up, z = left/right. Points sit mostly on the fold lines (gyri).
    const N = 46000;
    for (let i = 0; i < N; i += 1) {
      const y0 = 1 - ((i + 0.5) / N) * 2;
      const r0 = Math.sqrt(1 - y0 * y0);
      const phi = i * 2.399963229728653;
      const dx = Math.cos(phi) * r0, dy = y0, dz = Math.sin(phi) * r0;
      if (Math.abs(dz) < 0.05 && dy > -0.3) continue;                    // the gap between the hemispheres
      const { r, w } = cerebrumRadius(dx, dy, dz);
      let rr = r;
      const sylvian = dy - (-0.2 + 0.38 * (0.2 - dx));                    // lateral fissure groove
      const groove = Math.abs(dz) > 0.4 && dx > -0.5 && dx < 0.55 ? Math.exp(-(sylvian * sylvian) / 0.003) : 0;
      rr -= 0.08 * groove;
      const n = fbm(dx * 2.7 + 11, dy * 2.7 + 5, dz * 2.7 + 3);
      const band = Math.abs(((n * 9) % 1) - 0.5);                           // 0.5 on a fold line, 0 between
      const onLine = band > 0.43;
      const fill = (i % 9) === 0;
      if (!onLine && !fill && groove < 0.5) continue;
      rr *= onLine ? 1.012 : 0.985;                                         // ridges stand slightly proud
      const x = dx * rr * SX, y = dy * rr * SY, z = dz * rr * w + Math.sign(dz) * 0.025;
      add(x, y, z, dx, dy, dz, onLine ? 1 : groove > 0.5 ? 0.7 : 0.22);
    }

    // Cerebellum: tucked under the back of the cerebrum, with fine horizontal folds.
    for (let i = 0; i < 5200; i += 1) {
      const u = rand() * TAU, v = Math.acos(2 * rand() - 1);
      const dx = Math.sin(v) * Math.cos(u), dy = Math.cos(v), dz = Math.sin(v) * Math.sin(u);
      if (Math.abs(dz) < 0.05 && dy > -0.2) continue;
      const x = -0.56 + dx * 0.3, y = -0.5 + dy * 0.19, z = dz * 0.5;
      if (insideCerebrum(x, y, z)) continue;
      const folia = Math.abs(Math.sin((y + 0.6) * 105 + dx * 2));
      if (folia < 0.86 && (i % 6)) continue;
      add(x, y, z, dx, dy, dz, folia >= 0.86 ? 0.9 : 0.25);
    }

    // Brainstem: a tapering stalk under the middle.
    for (let i = 0; i < 1400; i += 1) {
      const t = rand(), a = rand() * TAU;
      const radius = 0.12 - t * 0.04;
      const cx = -0.16 - t * 0.13, cy = -0.4 - t * 0.52;
      const x = cx + Math.cos(a) * radius * 0.85, y = cy, z = Math.sin(a) * radius;
      if (insideCerebrum(x, y, z)) continue;
      const line = Math.abs(Math.sin(a * 5)) > 0.9;
      if (!line && i % 4) continue;
      add(x, y, z, Math.cos(a), 0, Math.sin(a), line ? 0.6 : 0.22);
    }
    return points;
  }

  const state = { points: null, canvas: null, ctx: null, glow: null, gctx: null, w: 0, h: 0, ratio: 1,
                  frame: 0, last: 0, start: performance.now(), colours: null };

  function colours() {
    const dark = document.documentElement.dataset.theme === "dark";
    return dark ? { dot: [150, 220, 255], hot: [225, 248, 255], glow: [60, 170, 255] }
                : { dot: [120, 205, 255], hot: [215, 245, 255], glow: [40, 150, 245] };
  }

  function size() {
    const box = state.canvas.parentElement.getBoundingClientRect();
    state.ratio = Math.min(window.devicePixelRatio || 1, 1.5);
    state.w = Math.max(160, box.width);
    state.h = Math.max(140, box.height);
    for (const [canvas, ctx, r] of [[state.canvas, state.ctx, state.ratio], [state.glow, state.gctx, GLOW_SCALE]]) {
      canvas.width = Math.round(state.w * r);
      canvas.height = Math.round(state.h * r);
      ctx.setTransform(r, 0, 0, r, 0, 0);
    }
    state.tiny.width = Math.max(8, Math.round(state.glow.width / 3));
    state.tiny.height = Math.max(8, Math.round(state.glow.height / 3));
    state.canvas.style.width = `${state.w}px`;
    state.canvas.style.height = `${state.h}px`;
  }

  const BUCKETS = 7;
  const GLOW_SCALE = 0.25;          // the glow canvas is about a sixth of the size; scaling up blurs it
  const buckets = Array.from({ length: BUCKETS }, () => []);

  function draw(now) {
    const { ctx, gctx, w, h } = state;
    const c = state.colours;
    const t = (now - state.start) / 1000;
    const yaw = -0.35 + Math.sin(t * 0.22) * 0.55;          // sway, mostly a side view like an anatomy plate
    const pitch = 0.16 + Math.sin(t * 0.17) * 0.05;
    const cy = Math.cos(yaw), sy = Math.sin(yaw), cp = Math.cos(pitch), sp = Math.sin(pitch);
    const scale = Math.min(w / 2.35, h / 1.85);
    const ox = w / 2, oy = h / 2 + h * 0.04;
    const scan = ((t * 0.28) % 1.6) - 0.8;                   // a band sweeping front to back
    buckets.forEach((b) => { b.length = 0; });

    for (const p of state.points) {
      // rotate around y (yaw), then x (pitch)
      let x = p.x * cy + p.z * sy;
      let z = -p.x * sy + p.z * cy;
      let y = p.y * cp - z * sp;
      z = p.y * sp + z * cp;
      const nz = (-p.nx * sy + p.nz * cy) * cp + p.ny * sp;   // normal toward viewer
      const depth = 3.2 / (3.2 + z);
      const sx = ox + x * scale * depth, syy = oy - y * scale * depth;
      const facing = Math.max(0, -nz);                         // 0 at the rim, 1 facing us
      const rim = 1 - facing;
      const front = (1 - z) * 0.5;                             // nearer = brighter
      let light = p.light * (0.45 + 0.6 * front) * (0.62 + 0.85 * rim * rim);
      const band = Math.exp(-((p.x - scan) ** 2) / 0.006);
      light += band * 0.55 * p.light;
      const level = Math.min(BUCKETS - 1, Math.floor(light * BUCKETS));
      if (level <= 0 && z > 0.2) continue;                      // skip the faintest far points
      buckets[level].push(sx, syy, (0.55 + front * 0.9) * (p.light > 0.9 ? 1.25 : 1));
    }

    ctx.clearRect(0, 0, w, h);
    gctx.clearRect(0, 0, w, h);
    ctx.globalCompositeOperation = "lighter";
    gctx.globalCompositeOperation = "lighter";
    for (let level = 0; level < BUCKETS; level += 1) {
      const list = buckets[level];
      if (!list.length) continue;
      const k = (level + 1) / BUCKETS;
      const col = level >= BUCKETS - 2 ? c.hot : c.dot;
      ctx.fillStyle = `rgba(${col[0]},${col[1]},${col[2]},${(0.2 + k * 0.8).toFixed(3)})`;
      gctx.fillStyle = `rgba(${c.glow[0]},${c.glow[1]},${c.glow[2]},${(k * 0.09).toFixed(3)})`;
      for (let i = 0; i < list.length; i += 3) {
        const s = list[i + 2];
        ctx.fillRect(list[i] - s / 2, list[i + 1] - s / 2, s, s);
        if (level >= 2 && (i / 3) % 2 === 0) gctx.fillRect(list[i] - s * 3, list[i + 1] - s * 3, s * 6, s * 6);
      }
    }
    // bloom: the glow layer is drawn at a small size and scaled up, which softens it like a blur
    // at a fraction of the cost of a canvas blur filter (that filter alone used a whole CPU core).
    ctx.globalCompositeOperation = "destination-over";
    ctx.imageSmoothingEnabled = true;
    ctx.imageSmoothingQuality = "high";
    // soften once more: shrink the glow to a quarter, then scale both up (a cheap two-step blur)
    const { tiny, tctx } = state;
    tctx.clearRect(0, 0, tiny.width, tiny.height);
    tctx.imageSmoothingEnabled = true;
    tctx.imageSmoothingQuality = "high";
    tctx.drawImage(state.glow, 0, 0, tiny.width, tiny.height);
    ctx.drawImage(tiny, 0, 0, tiny.width, tiny.height, 0, 0, w, h);
    ctx.globalAlpha = 0.7;
    ctx.drawImage(state.glow, 0, 0, state.glow.width, state.glow.height, 0, 0, w, h);
    ctx.globalAlpha = 1;
    ctx.globalCompositeOperation = "source-over";
  }

  function loop(now) {
    state.frame = 0;
    if (!state.canvas.isConnected) return;
    if (!window.harveyMotion.active()) return;            // resumes from harveyMotion.onChange
    const visible = state.canvas.offsetParent !== null;
    if (visible && now - state.last > 50) {               // 20 frames a second keeps the CPU free for speech and AI
      state.last = now;
      draw(now);
    }
    if (!still.matches) state.frame = requestAnimationFrame(loop);
  }

  function mount() {
    const core = document.querySelector("#os-dispatch .os-core");
    if (!core || state.canvas) return;
    core.querySelector("#os-brain")?.remove();
    state.canvas = document.createElement("canvas");
    state.canvas.className = "os-brain3d";
    state.canvas.setAttribute("aria-hidden", "true");
    state.ctx = state.canvas.getContext("2d");
    state.glow = document.createElement("canvas");
    state.gctx = state.glow.getContext("2d");
    state.tiny = document.createElement("canvas");
    state.tctx = state.tiny.getContext("2d");
    core.append(state.canvas);
    state.points = buildBrain();
    state.colours = colours();
    size();
    new ResizeObserver(() => { size(); draw(performance.now()); }).observe(core);
    new MutationObserver(() => { state.colours = colours(); draw(performance.now()); })
      .observe(document.documentElement, { attributes: true, attributeFilter: ["data-theme"] });
    window.harveyMotion.onChange(() => {
      if (window.harveyMotion.active() && !state.frame && !still.matches) state.frame = requestAnimationFrame(loop);
    });
    draw(performance.now());
    if (!still.matches) state.frame = requestAnimationFrame(loop);
  }

  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", mount);
  else mount();
  window.harveyBrain3d = { mount };
})();
