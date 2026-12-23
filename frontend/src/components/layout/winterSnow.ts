// Fixed landscape coordinates keep particles, the illustrated village and the snow line aligned.
const width = 240;
const height = 140;

function createSnow(canvas: HTMLCanvasElement) {
  const ctx = canvas.getContext("2d");
  if (!ctx) return;
  ctx.setTransform(2, 0, 0, 2, 0, 0);
  const flakes = Array.from({ length: 92 }, (_, i) => ({
    x: Math.random() * width,
    y: Math.random() * height,
    size: 0.4 + (i % 5) * 0.26,
    phase: Math.random() * Math.PI * 2,
  }));
  const powder: { x: number; y: number; dx: number; dy: number; life: number }[] = [];
  const bank = new Float32Array(width + 1);
  let time = 0;
  let gust = 0;
  let depth = 0;

  function surface(x: number) {
    return 127 + Math.sin(x / 20) * 3 - bank[x];
  }
  function deposit(x: number) {
    for (let at = Math.max(0, x - 24); at <= Math.min(width, x + 24); at++) {
      const limit =
        9 + 25 * Math.exp(-(((at - 37) / 30) ** 2)) + 17 * Math.exp(-(((at - 227) / 25) ** 2));
      const amount = Math.cos(((at - x) * Math.PI) / 48) ** 2;
      bank[at] += amount * (limit - bank[at]) * 0.055;
    }
  }

  function draw(dt: number) {
    if (!ctx) return;
    time += dt;
    gust *= Math.exp(-dt * 2);
    ctx.clearRect(0, 0, width, height);
    for (const flake of flakes) {
      flake.x =
        (flake.x +
          width +
          dt * (gust + Math.sin(time + flake.phase) * 9 + Math.cos(time * 0.6) * 6)) %
        width;
      flake.y += dt * (9 + flake.size * 16);
      const x = Math.floor(flake.x);
      if (flake.y >= surface(x)) {
        if (dt) deposit(x);
        flake.y = -2;
        flake.x = Math.random() * width;
      }
      ctx.fillStyle = "white";
      ctx.globalAlpha = Math.min(1, flake.size * 0.72);
      ctx.beginPath();
      ctx.arc(flake.x, flake.y, flake.size, 0, Math.PI * 2);
      ctx.fill();
    }
    ctx.globalAlpha = 1;
    const ice = ctx.createLinearGradient(0, 110, 0, 140);
    ice.addColorStop(0, "#ffffff");
    ice.addColorStop(1, "#b7d9ee");
    ctx.fillStyle = ice;
    ctx.beginPath();
    ctx.moveTo(0, height);
    for (let x = 0; x <= width; x++) ctx.lineTo(x, surface(x));
    ctx.lineTo(width, height);
    ctx.fill();
    ctx.fillStyle = "#eefaff";
    ctx.beginPath();
    ctx.moveTo(0, height);
    for (let x = 0; x <= width; x++) ctx.lineTo(x, surface(x) + 6 + 4 * Math.sin(x / 17));
    ctx.lineTo(width, height);
    ctx.fill();
    const nextDepth = Math.round(bank[37]);
    if (depth !== nextDepth) {
      depth = nextDepth;
      canvas.dataset.depth = String(depth);
    }
    for (let i = powder.length - 1; i >= 0; i--) {
      const p = powder[i];
      p.x += dt * p.dx;
      p.y += dt * p.dy;
      p.dy += dt * 160;
      p.life -= dt;
      if (p.life < 0) {
        powder.splice(i, 1);
        continue;
      }
      ctx.globalAlpha = p.life;
      ctx.fillStyle = i % 3 ? "#fff" : "#ffda79";
      ctx.beginPath();
      ctx.arc(p.x, p.y, 1.6, 0, Math.PI * 2);
      ctx.fill();
    }
    ctx.globalAlpha = 1;
  }
  return {
    draw,
    blow(direction: number) {
      gust = direction * 64;
    },
    burst() {
      gust = -85;
      powder.length = 0;
      for (let i = 0; i < 42; i++) {
        powder.push({
          x: 186,
          y: 112,
          dx: Math.random() * 160 - 80,
          dy: -45 - Math.random() * 100,
          life: 0.6 + Math.random() * 0.4,
        });
      }
    },
  };
}

export function animateSnow(canvas: HTMLCanvasElement) {
  const snow = createSnow(canvas);
  if (!snow) return;
  const motion = window.matchMedia("(prefers-reduced-motion: reduce), (forced-colors: active)");
  let visible = false;
  let frame = 0;
  let last = 0;
  const tick = (now: number) => {
    if (now - last >= 1000 / 30) {
      snow.draw(Math.min(0.08, (now - last) / 1000));
      last = now;
    }
    frame = requestAnimationFrame(tick);
  };
  const sync = () => {
    cancelAnimationFrame(frame);
    const still = motion.matches || canvas.dataset.paused === "true";
    canvas.dataset.still = String(still);
    if (visible && !document.hidden && !still) {
      last = performance.now();
      frame = requestAnimationFrame(tick);
    }
  };
  const visibility = new IntersectionObserver(([entry]) => {
    visible = entry.isIntersecting;
    sync();
  });
  visibility.observe(canvas);
  const changes = new MutationObserver((records) => {
    sync();
    if (
      canvas.dataset.still === "false" &&
      records.some((record) => record.attributeName === "data-stage")
    )
      snow.burst();
  });
  changes.observe(canvas, { attributes: true, attributeFilter: ["data-stage", "data-paused"] });
  const breeze = (event: PointerEvent) => snow.blow(Math.sign(event.movementX));
  canvas.addEventListener("pointermove", breeze);
  document.addEventListener("visibilitychange", sync);
  motion.addEventListener("change", sync);
  snow.draw(0);
  sync();
  return () => {
    visibility.disconnect();
    changes.disconnect();
    motion.removeEventListener("change", sync);
    document.removeEventListener("visibilitychange", sync);
    canvas.removeEventListener("pointermove", breeze);
    cancelAnimationFrame(frame);
  };
}
