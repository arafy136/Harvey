/* Harvey OS background: a network of nodes and links.
 * Pure decoration: drawn on one fixed canvas behind the app, reading its colours from CSS variables so
 * light and night mode both look right. It is drawn once (and again on resize or theme change), not
 * animated: every frame it moved, each frosted-glass panel above it had to re-blur its backdrop, which
 * cost more than a CPU core and slowed Harvey's speech recognition and local AI. */
(() => {
  const canvas = document.createElement("canvas");
  canvas.className = "os-network";
  canvas.setAttribute("aria-hidden", "true");
  const context = canvas.getContext("2d");
  const still = window.matchMedia("(prefers-reduced-motion: reduce)");
  let nodes = [];
  let packets = [];
  let lastPacket = 0;
  let width = 0;
  let height = 0;
  let ratio = 1;
  let colours = { node: "84,186,255", line: "84,186,255", glow: "120,220,255", strength: 1 };
  let frame = 0;
  let last = 0;

  function readColours() {
    const style = getComputedStyle(document.documentElement);
    const value = (name, fallback) => style.getPropertyValue(name).trim() || fallback;
    colours = {
      node: value("--net-node", "84,186,255"),
      line: value("--net-line", "84,186,255"),
      glow: value("--net-glow", "120,220,255"),
      strength: Number(value("--net-strength", "1")) || 1,
    };
  }

  function resize() {
    ratio = Math.min(window.devicePixelRatio || 1, 2);
    width = window.innerWidth;
    height = window.innerHeight;
    canvas.width = Math.round(width * ratio);
    canvas.height = Math.round(height * ratio);
    canvas.style.width = `${width}px`;
    canvas.style.height = `${height}px`;
    context.setTransform(ratio, 0, 0, ratio, 0, 0);
    const wanted = Math.round(Math.min(110, Math.max(36, (width * height) / 17000)));
    while (nodes.length < wanted) nodes.push(makeNode());
    nodes.length = wanted;
    draw(0);
  }

  function makeNode() {
    const angle = Math.random() * Math.PI * 2;
    const speed = 0.25 + Math.random() * 0.4; // pixels per frame at 30fps: a calm but visible drift
    return {
      x: Math.random() * window.innerWidth, y: Math.random() * window.innerHeight,
      vx: Math.cos(angle) * speed, vy: Math.sin(angle) * speed,
      r: 0.8 + Math.random() * 1.9, phase: Math.random() * Math.PI * 2, hub: Math.random() < 0.08,
    };
  }

  function draw(time) {
    context.clearRect(0, 0, width, height);
    const reach = Math.min(170, Math.max(110, width / 10));
    const s = colours.strength;
    for (let i = 0; i < nodes.length; i += 1) {
      const a = nodes[i];
      for (let j = i + 1; j < nodes.length; j += 1) {
        const b = nodes[j];
        const dx = a.x - b.x;
        const dy = a.y - b.y;
        const distance = Math.hypot(dx, dy);
        if (distance < reach) {
          context.strokeStyle = `rgba(${colours.line},${(1 - distance / reach) * 0.32 * s})`;
          context.lineWidth = a.hub || b.hub ? 0.9 : 0.6;
          context.beginPath();
          context.moveTo(a.x, a.y);
          context.lineTo(b.x, b.y);
          context.stroke();
        }
      }
    }
    for (const packet of packets) {
      const a = nodes[packet.a];
      const b = nodes[packet.b];
      if (!a || !b) continue;
      const x = a.x + (b.x - a.x) * packet.t;
      const y = a.y + (b.y - a.y) * packet.t;
      const glow = context.createRadialGradient(x, y, 0, x, y, 9);
      glow.addColorStop(0, `rgba(${colours.glow},${0.9 * s})`);
      glow.addColorStop(1, `rgba(${colours.glow},0)`);
      context.fillStyle = glow;
      context.beginPath();
      context.arc(x, y, 9, 0, Math.PI * 2);
      context.fill();
      context.strokeStyle = `rgba(${colours.glow},${0.55 * s})`;
      context.lineWidth = 1.2;
      context.beginPath();
      context.moveTo(a.x, a.y);
      context.lineTo(x, y);
      context.stroke();
    }
    for (const node of nodes) {
      const pulse = 0.55 + 0.45 * Math.sin(time / 1400 + node.phase);
      if (node.hub) {
        const halo = context.createRadialGradient(node.x, node.y, 0, node.x, node.y, 18);
        halo.addColorStop(0, `rgba(${colours.glow},${0.42 * pulse * s})`);
        halo.addColorStop(1, `rgba(${colours.glow},0)`);
        context.fillStyle = halo;
        context.beginPath();
        context.arc(node.x, node.y, 18, 0, Math.PI * 2);
        context.fill();
      }
      context.fillStyle = `rgba(${colours.node},${(0.35 + 0.45 * pulse) * s})`;
      context.beginPath();
      context.arc(node.x, node.y, node.hub ? node.r + 1.4 : node.r, 0, Math.PI * 2);
      context.fill();
    }
  }

  function step(time) {
    frame = 0;
    if (!window.harveyMotion.active()) return;   // resumes from harveyMotion.onChange
    frame = requestAnimationFrame(step);
    if (time - last < 50) return; // 20 frames a second is plenty for a slow drift
    const elapsed = Math.min(3, (time - last) / 33);   // speed stays the same at any frame rate
    last = time;
    if (time - lastPacket > 420 && packets.length < 14) {
      lastPacket = time;
      const reach = Math.min(170, Math.max(110, width / 10));
      const a = Math.floor(Math.random() * nodes.length);
      const near = nodes.map((n, i) => [i, Math.hypot(n.x - nodes[a].x, n.y - nodes[a].y)])
        .filter(([i, d]) => i !== a && d < reach);
      if (near.length) packets.push({ a, b: near[Math.floor(Math.random() * near.length)][0], t: 0, speed: 0.012 + Math.random() * 0.016 });
    }
    packets = packets.filter((packet) => {
      packet.t += packet.speed * elapsed;
      return packet.t < 1;
    });
    for (const node of nodes) {
      node.x += node.vx * elapsed;
      node.y += node.vy * elapsed;
      if (node.x < -20) node.x = width + 20;
      if (node.x > width + 20) node.x = -20;
      if (node.y < -20) node.y = height + 20;
      if (node.y > height + 20) node.y = -20;
    }
    draw(time);
  }

  function start() {
    cancelAnimationFrame(frame);
    frame = 0;
    draw(performance.now());        // one still frame; see the note at the top
  }

  function mount() {
    document.body.prepend(canvas);
    // Soft colour fields behind the glass panels: frosted glass needs colour behind it to read as glass.
    const aurora = document.createElement("div");
    aurora.className = "os-aurora";
    aurora.setAttribute("aria-hidden", "true");
    aurora.innerHTML = "<span></span><span></span><span></span><span></span>";
    document.body.prepend(aurora);
    readColours();
    resize();
    start();
    window.addEventListener("resize", resize);
    window.harveyMotion.onChange(start);
    still.addEventListener?.("change", start);
    new MutationObserver(() => { readColours(); draw(performance.now()); })
      .observe(document.documentElement, { attributes: true, attributeFilter: ["data-theme"] });
  }

  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", mount);
  else mount();
})();
