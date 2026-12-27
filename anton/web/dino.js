import { BIRD, CACTUS, DINO_X, PHASES, TALL, W, createScene, height, width } from "./dino-scene.js?v=11";
import { scoreboard, speaker, world } from "./game.js?v=11";
import { lettering, lettersReady } from "./pixels.js?v=11";
import { el, show } from "./ui.js?v=11";

const DINO_W = 40, DINO_H = 40, DUCK_H = 26;
const JUMP = 640, GRAVITY = 2700, DROP = 7500, EARLY_JUMP = 0.13;
const LEVELS = [
  { from: 0, speed: 310, gap: 0.85, spread: 0.65, most: 1, birds: 0, pairs: 0 },
  { from: 100, speed: 360, gap: 0.78, spread: 0.65, most: 2, birds: 0.2, pairs: 0 },
  { from: 300, speed: 415, gap: 0.72, spread: 0.6, most: 3, birds: 0.3, pairs: 0.2 },
  { from: 600, speed: 470, gap: 0.68, spread: 0.55, most: 3, birds: 0.35, pairs: 0.3 },
  { from: 1000, speed: 525, gap: 0.64, spread: 0.5, most: 4, birds: 0.35, pairs: 0.35 },
  { from: 1500, speed: 570, gap: 0.62, spread: 0.45, most: 4, birds: 0.4, pairs: 0.4 },
  { from: 2200, speed: 610, gap: 0.6, spread: 0.4, most: 4, birds: 0.4, pairs: 0.45 },
];
const SPEED_UP = 60, PAIR_GAP = 0.54, FLOCK = 0.5;
const STEP = 1 / 120, MAX_SCORE = 99999, RESTART_AFTER = 450;
const MILESTONE = 100, CHEER_FOR = 1500;
const BIRD_LOW = 6, BIRD_AT_HEAD = 24, BIRD_ABOVE = 58;

const TUNES = {
  jump: [[420, 760, 0, 0.09, "square"]],
  milestone: [[880, 880, 0, 0.07, "square"], [1175, 1175, 0.08, 0.12, "square"]],
  pass: [[660, 660, 0, 0.07, "square"], [880, 880, 0.08, 0.07, "square"], [1320, 1320, 0.16, 0.16, "square"]],
  crash: [[210, 55, 0, 0.3, "sawtooth"]],
};

const pad = (n) => String(n).padStart(5, "0");
const overlaps = (a, b) => a.x < b.x + b.w && b.x < a.x + a.w && a.y < b.y + b.h && b.y < a.y + a.h;

function newRun() {
  return { distance: 0, speed: LEVELS[0].speed, height: 0, rise: 0, ducking: false, wanted: 0, nextIn: W * 0.6, obstacles: [] };
}

const levelAt = (reached) => LEVELS.findLastIndex((level) => reached >= level.from);

function birds(x) {
  const lifts = Math.random() < 0.35 ? [BIRD_LOW] : Math.random() < FLOCK ? [BIRD_AT_HEAD, BIRD_ABOVE] : [BIRD_AT_HEAD];
  return lifts.map((lift) => ({ bird: true, x, lift, w: width(BIRD[0]), h: height(BIRD[0]) }));
}

function cacti(x, most) {
  const sprite = Math.random() < 0.5 ? CACTUS : TALL;
  const count = 1 + Math.floor(Math.random() * (sprite === TALL ? Math.min(2, most) : most));
  return { sprite, count, x, lift: 0, w: width(sprite) * count, h: height(sprite) };
}

function spawn(run, level) {
  if (Math.random() < level.birds) return birds(W);
  const first = cacti(W, level.most);
  if (Math.random() >= level.pairs) return [first];
  return [first, cacti(W + first.w + run.speed * PAIR_GAP, 1)];
}

function advance(run) {
  const moved = run.speed * STEP, level = LEVELS[levelAt(run.distance / 10)];
  run.distance += moved;
  run.speed = Math.min(level.speed, run.speed + SPEED_UP * STEP);
  if (run.height > 0 || run.rise > 0) {
    run.rise -= (run.ducking ? DROP : GRAVITY) * STEP;
    run.height = Math.max(0, run.height + run.rise * STEP);
    if (run.height === 0) run.rise = run.wanted > 0 && !run.ducking ? JUMP : 0;
  }
  run.wanted = Math.max(0, run.wanted - STEP);
  run.obstacles.forEach((o) => { o.x -= moved; });
  run.obstacles = run.obstacles.filter((o) => o.x + o.w > 0);
  run.nextIn -= moved;
  if (run.nextIn <= 0) {
    const spawned = spawn(run, level), tail = spawned.at(-1);
    run.obstacles.push(...spawned);
    run.nextIn = tail.x + tail.w - W + run.speed * (level.gap + Math.random() * level.spread);
  }
  const low = run.ducking && run.height === 0;
  const body = { x: DINO_X + 8, y: run.height + 4, w: low ? DINO_W : DINO_W - 16, h: (low ? DUCK_H : DINO_H) - 10 };
  return run.obstacles.find((o) => overlaps(body, { x: o.x + 3, y: o.lift + 3, w: o.w - 6, h: o.h - 6 }));
}

export async function dino(d) {
  document.title = d.t;
  await lettersReady();
  let run = newRun(), state = "ready", crashedAt = 0, last = 0, owed = 0, cheering = 0;
  const sound = speaker(), ranking = scoreboard(d, { playing: () => state === "running", hint: "Tu primera partida" });

  const canvas = el("canvas", { class: "track", role: "img", "aria-label": "Pista del dino" });
  const points = el("b", { class: "points" }, pad(0)), goal = el("span", { class: "goal" });
  const prompt = el("div", { class: "track-note" }), cheer = el("p", { class: "track-cheer", hidden: true });
  const jumpButton = el("button", { class: "big", type: "button" }, "Jugar");
  const duckButton = el("button", { class: "big quiet", type: "button" }, "Agacharse");
  const score = () => Math.min(MAX_SCORE, Math.floor(run.distance / 10));

  const notice = (title, text, ...more) => {
    prompt.replaceChildren(el("b", {}, title), el("span", {}, text), ...more);
    prompt.className = `track-note${more.length ? " over" : ""}`;
    prompt.hidden = false;
  };

  function celebrate(text) {
    cheer.textContent = text;
    cheer.hidden = false;
    clearTimeout(cheering);
    cheering = setTimeout(() => { cheer.hidden = true; }, CHEER_FOR);
  }

  function advanced(before, reached) {
    const passed = ranking.passed(before, reached), level = levelAt(reached);
    if (passed) {
      celebrate(`¡Pasaste a ${passed.name}!`);
      sound.play(...TUNES.pass);
    } else if (ranking.record && before <= ranking.record && reached > ranking.record) {
      celebrate("¡Nuevo récord!");
      sound.play(...TUNES.pass);
    } else if (level > levelAt(before)) {
      celebrate(`Nivel ${level + 1}: más rápido`);
      sound.play(...TUNES.pass);
    } else if (Math.floor(reached / MILESTONE) > Math.floor(before / MILESTONE)) {
      sound.play(...TUNES.milestone);
      points.classList.remove("pop");
      void points.offsetWidth;
      points.classList.add("pop");
    }
    points.textContent = pad(reached);
    goal.textContent = ranking.goal(reached);
  }

  function crash(obstacle) {
    state = "over";
    crashedAt = performance.now();
    run.ducking = false;
    const reached = score(), { beaten, gap } = ranking.finish(reached);
    cheer.hidden = true;
    scene.jolt();
    sound.play(...TUNES.crash);
    navigator.vibrate?.(60);
    goal.textContent = ranking.rest();
    const fate = obstacle.bird ? "Te bajó un pájaro" : "Te comiste un cactus";
    const title = beaten ? "¡Nuevo récord!" : fate;
    notice(title, gap, el("strong", {}, reached));
    ranking.heard.textContent = `${title}${title.endsWith("!") ? "" : "."} Hiciste ${reached}. ${gap}`;
    label();
  }

  function label() {
    jumpButton.textContent = { ready: "Jugar", running: "Saltar", paused: "Seguir", over: "Otra vez" }[state];
  }

  function leap() {
    run.rise = JUMP;
    scene.puff(5);
    sound.play(...TUNES.jump);
  }

  function jump() {
    sound.wake();
    if (state === "over" && performance.now() - crashedAt < RESTART_AFTER) return;
    if (state === "ready" || state === "over") run = newRun();
    if (state !== "running") {
      state = "running";
      prompt.hidden = true;
      ranking.heard.textContent = "";
      label();
      goal.textContent = ranking.goal(score());
      return;
    }
    if (run.height > 0) run.wanted = EARLY_JUMP;
    else if (!run.ducking) leap();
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
    notice("En pausa", "Toca para seguir");
    label();
  }

  const scene = createScene(canvas);
  function frame(now) {
    if (state === "running") {
      owed += Math.min(0.1, (now - last) / 1000);
      while (owed >= STEP && state === "running") {
        owed -= STEP;
        const before = score(), airborne = run.height > 0;
        const hit = advance(run);
        if (airborne && run.height === 0) {
          scene.puff(7);
          if (run.rise > 0) sound.play(...TUNES.jump);
        }
        if (score() > before) advanced(before, score());
        if (hit) crash(hit);
      }
    } else owed = 0;
    last = now;
    scene.paint(run, state, ranking.rivals, now);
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
    if (e.target.closest?.(".exit, .ranking, .mute, .naming") || e.altKey || e.ctrlKey || e.metaKey) return;
    if (e.code === "ArrowDown") { e.preventDefault(); duck(true); }
    if (["Space", "ArrowUp", "Enter"].includes(e.code)) { e.preventDefault(); if (!e.repeat) jump(); }
  });
  document.addEventListener("keyup", (e) => { if (e.code === "ArrowDown") duck(false); });
  document.addEventListener("pointerup", () => { if (state === "running") sound.wake(); });
  document.addEventListener("visibilitychange", () => { if (document.hidden) pause(); });

  world("", PHASES[0]);
  show(el("header", { class: "top" }, lettering("h1", d.t, { size: 22 }), points), el("div", { class: "under" }, goal, sound.mute),
    el("section", { class: "stage", "aria-live": "off" }, canvas, cheer, prompt),
    el("section", { class: "play" }, el("div", { class: "pad" }, duckButton, jumpButton), ranking.form, ranking.heard),
    ranking.section);
  notice("Toca para jugar", "Cuidado con los cactus y los pájaros");
  goal.textContent = ranking.rest();
  requestAnimationFrame(frame);
}
