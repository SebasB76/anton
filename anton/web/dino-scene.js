export const SCALE = 3;
const PIXEL = 2, EDGE = 1;
export const W = 400, H = 250, GROUND = 212, DINO_X = 24;
const VIEW = { w: W, h: H, ground: GROUND };
const PHASE = 400, FADE = 60, COLUMN = 4;

const BODY = [
  "..........########..", ".........##.#######.", ".........##########.", ".........##########.",
  ".........#####......", ".........########...", "#.......#####.......", "#......######.......",
  "##....#########.....", "###..########.#.....", "#############.......", ".############.......",
  ".###########........", "..##########........", "...########.........", "....######..........",
];
export const STAND = [...BODY, "....###.##..........", "....##...#..........", "....#....#..........", "....##...##........."];
const RUN = [
  [...BODY, "....###.##..........", ".....##..#..........", ".........#..........", ".........##........."],
  [...BODY, "....###.##..........", "....##...##.........", "....#...............", "....##.............."],
];
const LOW = [
  "................########..", "#..............##.#######.", "##...#########.##########.", "#########################.",
  ".##################.......", "..#####################...", "...#############..........", "....###########...........",
  ".....#####.####...........",
];
const DUCK = [
  [...LOW, ".....##.....#.............", ".....#......##............", ".....##...................", ".........................."],
  [...LOW, ".....###...##.............", "......##...#..............", "...........##.............", ".........................."],
];
export const CACTUS = [
  "...##...", "...##...", "...##..#", "#..##..#", "#..##..#", "#..##..#", "#..#####", "#..####.",
  "#####...", ".####...", "...##...", "...##...", "...##...", "...##...", "...##...",
];
export const TALL = [
  "....###....", "....###....", "....###....", "....###..##", "....###..##", "##..###..##", "##..###..##", "##..###..##",
  "##..###..##", "##..#######", "##..######.", "#######....", ".######....", "....###....", "....###....", "....###....",
  "....###....", "....###....", "....###....", "....###....", "....###....",
];
export const BIRD = [
  ["....#...........", "....##..........", "..#.###.........", ".##.####........", "#############...", "...#############",
    "....#########...", ".....######.....", "................", "................", "................"],
  ["................", "................", "..#.............", ".##.............", "#############...", "...#############",
    "....#########...", "....#######.....", "....####........", "....##..........", "....#..........."],
];

export const PHASES = [
  { top: "#2f1b57", low: "#f58f52", far: "#a14a70", near: "#642f63", ground: "#35203f", grain: "#7a4a72", cloud: "#ffb98a",
    disc: "#ffe0a3", discY: 128, stars: 0.15 },
  { top: "#070b1f", low: "#243063", far: "#1c2650", near: "#141b3c", ground: "#0d1229", grain: "#39457a", cloud: "#34407a",
    disc: "#f1efe2", discY: 48, stars: 1 },
  { top: "#4a3a7d", low: "#f7b7a3", far: "#b8799a", near: "#7a5487", ground: "#4a3560", grain: "#8f6f9f", cloud: "#ffd9cc",
    disc: "#fff0c9", discY: 122, stars: 0.1 },
  { top: "#4aa3df", low: "#d6f0f2", far: "#9cc9c4", near: "#6fab9b", ground: "#d9b77e", grain: "#a98550", cloud: "#ffffff",
    disc: "#fff3b8", discY: 46, stars: 0 },
];
export const DARK = "#14101f", CACTUS_GREEN = "#3fb871", BIRD_CREAM = "#f3e6cf", FLAG_INK = "#ffffff";
const STARS = Array.from({ length: 34 }, (_, i) => ({ x: (i * 97) % W, y: 6 + ((i * 53) % 110), size: i % 5 ? 1 : 2 }));
const CLOUD = ["....#####.......", "..#########.###.", "################"];
const STILL = matchMedia("(prefers-reduced-motion: reduce)");

export const width = (sprite) => sprite[0].length * PIXEL;
export const height = (sprite) => sprite.length * PIXEL;
const channels = (hex) => [1, 3, 5].map((i) => parseInt(hex.slice(i, i + 2), 16));
const snap = (v) => Math.round(v * SCALE) / SCALE;
const wrap = (v, size) => ((v % size) + size) % size;

export function mix(a, b, t) {
  const to = channels(b);
  return `#${channels(a).map((v, i) => Math.round(v + (to[i] - v) * t).toString(16).padStart(2, "0")).join("")}`;
}

export function blend(from, to, t) {
  return Object.fromEntries(Object.keys(from).map((key) => [key,
    typeof from[key] === "string" ? mix(from[key], to[key], t) : from[key] + (to[key] - from[key]) * t]));
}

export function surround(colors) {
  document.body.style.setProperty("--above", colors.top);
  document.body.style.setProperty("--below", colors.ground);
}

function sky(points) {
  const at = Math.floor(points / PHASE), into = points % PHASE;
  const now = PHASES[at % PHASES.length], next = PHASES[(at + 1) % PHASES.length];
  const t = Math.max(0, (into - (PHASE - FADE)) / FADE);
  return blend(now, next, t);
}

function cut(sprite, color) {
  const canvas = document.createElement("canvas");
  canvas.width = (width(sprite) + EDGE * 2) * SCALE;
  canvas.height = (height(sprite) + EDGE * 2) * SCALE;
  const ctx = canvas.getContext("2d");
  ctx.scale(SCALE, SCALE);
  const cells = sprite.flatMap((row, r) => [...row].flatMap((cell, c) => (cell === "#" ? [[r, c]] : [])));
  ctx.fillStyle = DARK;
  cells.forEach(([r, c]) => ctx.fillRect(c * PIXEL, r * PIXEL, PIXEL + EDGE * 2, PIXEL + EDGE * 2));
  const light = mix(color, "#ffffff", 0.35);
  cells.forEach(([r, c]) => {
    ctx.fillStyle = sprite[r - 1]?.[c] === "#" ? color : light;
    ctx.fillRect(EDGE + c * PIXEL, EDGE + r * PIXEL, PIXEL, PIXEL);
  });
  return canvas;
}

function hills(ctx, view, distance, color, base, tall, stretch) {
  ctx.fillStyle = color;
  const first = Math.floor(distance / COLUMN);
  for (let i = 0; i <= view.w / COLUMN + 1; i++) {
    const at = (first + i) * COLUMN / stretch;
    const top = Math.round((base + tall * (Math.sin(at) + 0.6 * Math.sin(at * 2.3 + 1) + 0.3 * Math.sin(at * 5.1))) / COLUMN) * COLUMN;
    ctx.fillRect(snap(i * COLUMN - (distance % COLUMN)), view.ground - top, COLUMN + 0.4, top);
  }
}

export function backdrop(ctx, view, distance, colors, now) {
  const air = ctx.createLinearGradient(0, 0, 0, view.ground);
  air.addColorStop(0, colors.top);
  air.addColorStop(1, colors.low);
  ctx.fillStyle = air;
  ctx.fillRect(-8, -8, view.w + 16, view.h + 16);
  ctx.fillStyle = "#ffffff";
  STARS.forEach((star, i) => {
    ctx.globalAlpha = colors.stars * (0.45 + 0.4 * Math.sin(now / 700 + i));
    ctx.fillRect(star.x, star.y, star.size, star.size);
  });
  ctx.globalAlpha = 1;
  ctx.fillStyle = colors.disc;
  for (let y = -20; y < 20; y += PIXEL) {
    const half = Math.round(Math.sqrt(400 - (y + 1) ** 2) / PIXEL) * PIXEL;
    ctx.fillRect(Math.round(colors.discX ?? 300) - half, Math.round(colors.discY) + y, half * 2, PIXEL);
  }
  ctx.fillStyle = colors.cloud;
  ctx.globalAlpha = 0.55;
  for (let i = 0; i < 4; i++) {
    const x = snap(wrap(i * 131 + 40 - distance * 0.06, view.w + 60) - 50), y = 34 + ((i * 37) % 62);
    CLOUD.forEach((row, r) => [...row].forEach((cell, c) => { if (cell === "#") ctx.fillRect(x + c * 3, y + r * 3, 3, 3); }));
  }
  ctx.globalAlpha = 1;
  hills(ctx, view, distance * 0.12, colors.far, 46, 13, 58);
  hills(ctx, view, distance * 0.3 + 500, colors.near, 22, 9, 36);
  ctx.fillStyle = colors.ground;
  ctx.fillRect(-8, view.ground - 1, view.w + 16, view.h - view.ground + 9);
  ctx.fillStyle = colors.grain;
  ctx.fillRect(-8, view.ground - 1, view.w + 16, 1);
  for (let i = 0; i < 18; i++) {
    ctx.fillRect(snap(wrap(i * 47 - distance, view.w + 40) - 20), view.ground + 5 + ((i * 11) % 28), 3 + (i % 4) * 3, 1);
  }
}

export function createScene(canvas) {
  canvas.width = W * SCALE;
  canvas.height = H * SCALE;
  const ctx = canvas.getContext("2d");
  const style = getComputedStyle(document.documentElement);
  const accent = style.getPropertyValue("--accent").trim(), font = style.getPropertyValue("--sans").trim() || "sans-serif";
  const cuts = new Map();
  let dust = [], shake = 0, last = 0;

  const stamp = (sprite, x, lift, color) => {
    if (!cuts.has(sprite)) cuts.set(sprite, cut(sprite, color));
    ctx.drawImage(cuts.get(sprite), snap(x) - EDGE, snap(GROUND - lift - height(sprite)) - EDGE,
      width(sprite) + EDGE * 2, height(sprite) + EDGE * 2);
  };

  function flags(distance, rivals) {
    ctx.font = `600 17px ${font}`;
    ctx.textBaseline = "middle";
    rivals.forEach((rival, i) => {
      const x = snap(DINO_X + 20 + rival.score * 10 - distance);
      if (x < -160 || x > W) return;
      const label = rival.name.length > 12 ? `${rival.name.slice(0, 11)}…` : rival.name;
      const wide = ctx.measureText(label).width + 14, top = GROUND - 142 + (i % 2) * 28;
      ctx.fillStyle = DARK;
      ctx.globalAlpha = 0.55;
      ctx.fillRect(x, top, 2, GROUND - top);
      ctx.globalAlpha = 0.85;
      ctx.fillRect(x, top, wide, 24);
      ctx.globalAlpha = 1;
      ctx.fillStyle = FLAG_INK;
      ctx.fillText(label, x + 7, top + 13);
    });
  }

  function hero(run, state) {
    const low = run.ducking && run.height === 0, beat = Math.floor(run.distance / 28) % 2;
    const sprite = low ? DUCK[beat] : state === "running" && run.height === 0 ? RUN[beat] : STAND;
    stamp(sprite, DINO_X, run.height, accent);
    const x = snap(DINO_X) + (low ? 17 : 11) * PIXEL, y = snap(GROUND - run.height - height(sprite)) + PIXEL;
    ctx.fillStyle = "#ffffff";
    if (state === "over") {
      ctx.fillRect(x - 1, y - 1, 5, 5);
      ctx.fillStyle = DARK;
      ctx.fillRect(x + 1, y + 1, 2, 2);
    } else if (state !== "ready" || last % 2600 > 140) ctx.fillRect(x, y, PIXEL, PIXEL);
  }

  function drift(seconds, speed) {
    dust = dust.filter((p) => (p.life -= seconds) > 0);
    dust.forEach((p) => {
      p.x += (p.vx - speed) * seconds;
      p.y += p.vy * seconds;
      ctx.globalAlpha = Math.min(1, p.life * 3);
      ctx.fillRect(snap(p.x), snap(p.y), PIXEL, PIXEL);
    });
    ctx.globalAlpha = 1;
  }

  return {
    puff(amount) {
      for (let i = 0; i < amount; i++) {
        dust.push({ x: DINO_X + 8 + Math.random() * 18, y: GROUND - 2, vx: 60 + Math.random() * 120, vy: -10 - Math.random() * 45,
          life: 0.2 + Math.random() * 0.25 });
      }
    },
    jolt() { if (!STILL.matches) shake = 0.28; },
    paint(run, state, rivals, now) {
      const seconds = Math.min(0.05, (now - last) / 1000), colors = sky(run.distance / 10);
      last = now;
      shake = Math.max(0, shake - seconds);
      const swing = () => (Math.random() - 0.5) * shake * 26;
      ctx.setTransform(SCALE, 0, 0, SCALE, swing() * SCALE, swing() * SCALE);
      backdrop(ctx, VIEW, run.distance, colors, now);
      surround(colors);
      if (state !== "ready") flags(run.distance, rivals);
      run.obstacles.forEach((o) => {
        if (o.bird) return stamp(BIRD[Math.floor(run.distance / 60) % 2], o.x, o.lift, BIRD_CREAM);
        for (let i = 0; i < o.count; i++) stamp(o.sprite, o.x + i * width(o.sprite), 0, CACTUS_GREEN);
      });
      ctx.fillStyle = mix(colors.grain, "#ffffff", 0.35);
      drift(seconds, state === "running" ? run.speed * 0.6 : 0);
      hero(run, state);
    },
  };
}
