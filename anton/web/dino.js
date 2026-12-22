const W = 400, H = 170, GROUND = 148, SCALE = 3, PIXEL = 2;
const DINO_X = 24, DINO_W = 40, DINO_H = 40, DUCK_H = 26;
const JUMP = 560, GRAVITY = 2000, DROP = 6000;
const START_SPEED = 240, TOP_SPEED = 500, SPEED_UP = 4.5;
const STEP = 1 / 120, MAX_SCORE = 99999, BIRDS_FROM = 250, RESTART_AFTER = 450, REFRESH = 10000;

const BODY = [
  "..........########..", ".........##.#######.", ".........##########.", ".........##########.",
  ".........#####......", ".........########...", "#.......#####.......", "#......######.......",
  "##....#########.....", "###..########.#.....", "#############.......", ".############.......",
  ".###########........", "..##########........", "...########.........", "....######..........",
];
const STAND = [...BODY, "....###.##..........", "....##...#..........", "....#....#..........", "....##...##........."];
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
const CACTUS = [
  "...##...", "...##...", "...##..#", "#..##..#", "#..##..#", "#..##..#", "#..#####", "#..####.",
  "#####...", ".####...", "...##...", "...##...", "...##...", "...##...", "...##...",
];
const TALL = [
  "....###....", "....###....", "....###....", "....###..##", "....###..##", "##..###..##", "##..###..##", "##..###..##",
  "##..###..##", "##..#######", "##..######.", "#######....", ".######....", "....###....", "....###....", "....###....",
  "....###....", "....###....", "....###....", "....###....", "....###....",
];
const BIRD = [
  ["....#...........", "....##..........", "..#.###.........", ".##.####........", "#############...", "...#############",
    "....#########...", ".....######.....", "................", "................", "................"],
  ["................", "................", "..#.............", ".##.............", "#############...", "...#############",
    "....#########...", "....#######.....", "....####........", "....##..........", "....#..........."],
];
const BIRD_LOW = 6, BIRD_AT_HEAD = 32;

const pad = (n) => String(n).padStart(5, "0");
const overlaps = (a, b) => a.x < b.x + b.w && b.x < a.x + a.w && a.y < b.y + b.h && b.y < a.y + a.h;
const width = (sprite) => sprite[0].length * PIXEL;
const height = (sprite) => sprite.length * PIXEL;

function remembered(key) {
  try { return localStorage.getItem(`anton-dino-${key}`) || ""; } catch { return ""; }
}

function remember(key, value) {
  try { localStorage.setItem(`anton-dino-${key}`, value); } catch { return; }
}

function newRun() {
  return { distance: 0, speed: START_SPEED, height: 0, rise: 0, ducking: false, nextIn: W * 0.6, obstacles: [] };
}

function spawn(run) {
  if (run.distance / 10 > BIRDS_FROM && Math.random() < 0.3) {
    return { bird: true, x: W, lift: Math.random() < 0.5 ? BIRD_LOW : BIRD_AT_HEAD, w: width(BIRD[0]), h: height(BIRD[0]) };
  }
  const sprite = Math.random() < 0.5 ? CACTUS : TALL;
  const most = sprite === CACTUS ? 3 : 2;
  const count = run.speed < START_SPEED + 30 ? 1 : 1 + Math.floor(Math.random() * most);
  return { sprite, count, x: W, lift: 0, w: width(sprite) * count, h: height(sprite) };
}

function advance(run) {
  const moved = run.speed * STEP;
  run.distance += moved;
  run.speed = Math.min(TOP_SPEED, run.speed + SPEED_UP * STEP);
  if (run.height > 0 || run.rise > 0) {
    run.rise -= (run.ducking ? DROP : GRAVITY) * STEP;
    run.height = Math.max(0, run.height + run.rise * STEP);
    if (run.height === 0) run.rise = 0;
  }
  run.obstacles.forEach((o) => { o.x -= moved; });
  run.obstacles = run.obstacles.filter((o) => o.x + o.w > 0);
  run.nextIn -= moved;
  if (run.nextIn <= 0) {
    const obstacle = spawn(run);
    run.obstacles.push(obstacle);
    run.nextIn = obstacle.w + run.speed * (0.95 + Math.random() * 0.9);
  }
  const low = run.ducking && run.height === 0;
  const body = { x: DINO_X + 8, y: run.height + 4, w: low ? DINO_W : DINO_W - 16, h: (low ? DUCK_H : DINO_H) - 10 };
  return run.obstacles.find((o) => overlaps(body, { x: o.x + 3, y: o.lift + 3, w: o.w - 6, h: o.h - 6 }));
}

function painter(canvas) {
  canvas.width = W * SCALE;
  canvas.height = H * SCALE;
  const ctx = canvas.getContext("2d");
  const colors = getComputedStyle(document.documentElement);
  const [accent, ink, faint] = ["--accent", "--ink-2", "--ink-4"].map((name) => colors.getPropertyValue(name).trim());
  const snap = (v) => Math.round(v * SCALE) / SCALE;
  const stamp = (sprite, x, lift) => {
    const left = snap(x), top = snap(GROUND - lift - height(sprite));
    sprite.forEach((row, r) => [...row].forEach((cell, c) => {
      if (cell === "#") ctx.fillRect(left + c * PIXEL, top + r * PIXEL, PIXEL, PIXEL);
    }));
  };
  return (run, running) => {
    const beat = Math.floor(run.distance / 28) % 2;
    ctx.setTransform(SCALE, 0, 0, SCALE, 0, 0);
    ctx.clearRect(0, 0, W, H);
    ctx.fillStyle = faint;
    ctx.fillRect(0, GROUND - 1, W, 1);
    for (let i = 0; i < 12; i++) {
      const x = W - ((run.distance + i * 41) % (W + 40));
      ctx.fillRect(snap(x), GROUND + 5 + ((i * 7) % 13), 3 + (i % 3) * 3, 1);
    }
    for (let i = 0; i < 3; i++) {
      const x = W - ((run.distance * 0.15 + i * 170 + 60) % (W + 60)), y = 50 + ((i * 17) % 30);
      ctx.fillRect(snap(x), y, 40, 1);
      ctx.fillRect(snap(x + 7), y - 4, 24, 1);
    }
    ctx.fillStyle = ink;
    run.obstacles.forEach((o) => {
      if (o.bird) return stamp(BIRD[Math.floor(run.distance / 60) % 2], o.x, o.lift);
      for (let i = 0; i < o.count; i++) stamp(o.sprite, o.x + i * width(o.sprite), 0);
    });
    ctx.fillStyle = accent;
    if (run.ducking && run.height === 0) stamp(DUCK[beat], DINO_X, 0);
    else stamp(running && run.height === 0 ? RUN[beat] : STAND, DINO_X, run.height);
  };
}

export function dino(d, { el, show, head }) {
  document.title = d.t;
  let run = newRun(), state = "ready", crashedAt = 0, last = 0, owed = 0, unsent = 0;
  let name = remembered("name"), record = Number(remembered("record")) || 0;

  const canvas = el("canvas", { class: "track", role: "img", "aria-label": "Pista del dino" });
  const points = el("b", {}, pad(0)), best = el("span", {}, `Récord ${pad(record)}`);
  const prompt = el("p", { class: "track-note" }, "Toca para jugar");
  const jumpButton = el("button", { class: "btn btn-accent", type: "button" }, "Saltar");
  const duckButton = el("button", { class: "btn btn-quiet", type: "button" }, "Agacharse");
  const status = el("p", { class: "meta" });
  const retry = el("button", { class: "btn btn-quiet sm", type: "button", hidden: true, onclick: () => publish() }, "Reintentar");
  const input = el("input", { type: "text", maxlength: "24", placeholder: "Tu nombre", "aria-label": "Tu nombre en el ranking",
    autocomplete: "nickname", enterkeyhint: "done", value: name });
  const form = el("form", { class: "add", hidden: true }, input, el("button", { class: "btn btn-accent", type: "submit" }, "Guardar"));
  const rename = el("button", { class: "reveal", type: "button", onclick: () => { form.hidden = false; input.focus(); } }, "Cambiar nombre");
  const places = el("ol", { class: "places" });
  const score = () => Math.min(MAX_SCORE, Math.floor(run.distance / 10));

  function introduce() {
    rename.hidden = !name;
    if (name) status.textContent = `Juegas como ${name}.`;
    else status.textContent = unsent ? `Hiciste ${unsent}. Pon tu nombre para entrar al ranking.` : "Tu puntaje entra al ranking al terminar la partida.";
    form.hidden = Boolean(name) || !unsent;
  }

  function rank(rows) {
    places.replaceChildren(...(rows.length ? rows.map((row, i) => el("li", { class: row.name.toLowerCase() === name.toLowerCase() ? "me" : "" },
      el("span", { class: "pos" }, i + 1), el("span", { class: "x" }, row.name), el("b", {}, row.score)))
      : [el("li", {}, el("span", { class: "x" }, "Nadie ha jugado todavía."))]));
  }

  async function board(body) {
    const res = await fetch(`api/dino/${encodeURIComponent(d.board)}`, body
      ? { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) } : {});
    if (!res.ok) throw new Error(res.status);
    rank((await res.json()).rows);
  }

  async function publish() {
    if (!unsent || !name) return introduce();
    const sent = unsent;
    retry.hidden = true;
    try {
      await board({ name, score: sent });
      if (unsent === sent) unsent = 0;
      introduce();
    } catch {
      status.textContent = `No se guardó tu puntaje de ${unsent}. Revisa tu conexión.`;
      retry.hidden = false;
    }
  }

  const refresh = () => { if (!document.hidden && state !== "running") board().catch(() => {}); };

  function crash(obstacle) {
    state = "over";
    crashedAt = performance.now();
    run.ducking = false;
    const reached = score();
    unsent = Math.max(unsent, reached);
    if (reached > record) {
      record = reached;
      remember("record", record);
    }
    best.textContent = `Récord ${pad(record)}`;
    prompt.textContent = `${obstacle.bird ? "Te bajó un pájaro" : "Te comiste un cactus"} · Toca para volver a jugar`;
    prompt.hidden = false;
    publish();
  }

  function jump() {
    if (state === "over" && performance.now() - crashedAt < RESTART_AFTER) return;
    if (state === "ready" || state === "over") run = newRun();
    if (state !== "running") {
      state = "running";
      prompt.hidden = true;
      return;
    }
    if (run.height === 0 && !run.ducking) run.rise = JUMP;
  }

  function duck(on) {
    if (on && state === "running") {
      run.ducking = true;
      run.rise = Math.min(run.rise, 0);
    } else run.ducking = false;
  }

  function pause() {
    if (state !== "running") return;
    state = "paused";
    duck(false);
    prompt.textContent = "En pausa · Toca para seguir";
    prompt.hidden = false;
  }

  const paint = painter(canvas);
  function frame(now) {
    if (state === "running") {
      owed += Math.min(0.1, (now - last) / 1000);
      while (owed >= STEP && state === "running") {
        owed -= STEP;
        const hit = advance(run);
        if (hit) crash(hit);
      }
      points.textContent = pad(score());
    } else owed = 0;
    last = now;
    paint(run, state === "running");
    requestAnimationFrame(frame);
  }

  const press = (node, down, up) => {
    node.addEventListener("pointerdown", (e) => { e.preventDefault(); document.activeElement?.blur(); down(); });
    if (up) ["pointerup", "pointercancel", "pointerleave"].forEach((type) => node.addEventListener(type, up));
    node.addEventListener("contextmenu", (e) => e.preventDefault());
  };
  press(canvas, jump);
  press(jumpButton, jump);
  press(duckButton, () => duck(true), () => duck(false));
  document.addEventListener("keydown", (e) => {
    if (e.target.closest?.(".ranking") || e.altKey || e.ctrlKey || e.metaKey) return;
    if (e.code === "ArrowDown") { e.preventDefault(); duck(true); }
    if (["Space", "ArrowUp", "Enter"].includes(e.code)) { e.preventDefault(); if (!e.repeat) jump(); }
  });
  document.addEventListener("keyup", (e) => { if (e.code === "ArrowDown") duck(false); });
  document.addEventListener("visibilitychange", () => { if (document.hidden) pause(); else refresh(); });
  form.addEventListener("submit", (e) => {
    e.preventDefault();
    const typed = input.value.trim();
    if (!typed) return input.focus();
    name = typed;
    remember("name", name);
    input.blur();
    introduce();
    publish();
  });

  show(head(d.t, d.g, "🦖"),
    el("section", { class: "card game", "aria-live": "off" },
      el("div", { class: "hud" }, best, points),
      el("div", { class: "stage" }, canvas, prompt),
      el("div", { class: "pad" }, duckButton, jumpButton)),
    el("section", { class: "card sec ranking" }, el("h2", {}, "Ranking del grupo"), places,
      el("div", { class: "player" }, status, retry, rename), form));
  introduce();
  board().catch(() => { places.replaceChildren(el("li", {}, el("span", { class: "x" }, "No pude cargar el ranking."))); });
  setInterval(refresh, REFRESH);
  requestAnimationFrame(frame);
}
