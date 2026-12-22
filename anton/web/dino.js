import { BIRD, CACTUS, DINO_X, TALL, W, createScene, height, width } from "./dino-scene.js?v=9";
import { el, head, icon, show } from "./ui.js?v=9";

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
const STEP = 1 / 120, MAX_SCORE = 99999, RESTART_AFTER = 450, REFRESH = 10000;
const MILESTONE = 100, CHEER_FOR = 1500, CLIMB = 420, MEDALS = ["🥇", "🥈", "🥉"];
const BIRD_LOW = 6, BIRD_AT_HEAD = 24, BIRD_ABOVE = 58;

const pad = (n) => String(n).padStart(5, "0");
const overlaps = (a, b) => a.x < b.x + b.w && b.x < a.x + a.w && a.y < b.y + b.h && b.y < a.y + a.h;

function remembered(key) {
  try { return localStorage.getItem(`anton-dino-${key}`) || ""; } catch { return ""; }
}

function remember(key, value) {
  try { localStorage.setItem(`anton-dino-${key}`, value); } catch { return; }
}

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

function speaker() {
  let audio = null, on = remembered("sound") !== "off";
  const note = (from, to, start, lasts, type) => {
    const at = audio.currentTime + start, tone = audio.createOscillator(), gain = audio.createGain();
    tone.type = type;
    tone.frequency.setValueAtTime(from, at);
    tone.frequency.exponentialRampToValueAtTime(to, at + lasts);
    gain.gain.setValueAtTime(0.05, at);
    gain.gain.exponentialRampToValueAtTime(0.001, at + lasts);
    tone.connect(gain).connect(audio.destination);
    tone.start(at);
    tone.stop(at + lasts);
  };
  const play = (...notes) => { if (on && audio?.state === "running") notes.forEach((n) => note(...n)); };
  return {
    get on() { return on; },
    wake() {
      if (!on || !window.AudioContext) return;
      audio ??= new AudioContext();
      if (audio.state === "suspended") audio.resume().catch(() => {});
    },
    toggle() {
      on = !on;
      remember("sound", on ? "on" : "off");
    },
    jump: () => play([420, 760, 0, 0.09, "square"]),
    milestone: () => play([880, 880, 0, 0.07, "square"], [1175, 1175, 0.08, 0.12, "square"]),
    pass: () => play([660, 660, 0, 0.07, "square"], [880, 880, 0.08, 0.07, "square"], [1320, 1320, 0.16, 0.16, "square"]),
    crash: () => play([210, 55, 0, 0.3, "sawtooth"]),
  };
}

export function dino(d) {
  document.title = d.t;
  let run = newRun(), state = "ready", crashedAt = 0, last = 0, owed = 0, unsent = 0;
  let renaming = false, name = remembered("name"), record = Number(remembered("record")) || 0, rivals = [], cheering = 0;
  const sound = speaker();

  const canvas = el("canvas", { class: "track", role: "img", "aria-label": "Pista del dino" });
  const points = el("b", {}, pad(0)), goal = el("span", { class: "goal" });
  const prompt = el("div", { class: "track-note" }), cheer = el("p", { class: "track-cheer", hidden: true });
  const heard = el("p", { class: "sr-only", role: "status" });
  const mute = el("button", { class: "mute", type: "button", "aria-label": "Sonido", onclick: () => { sound.toggle(); sound.wake(); hear(); } });
  const jumpButton = el("button", { class: "btn btn-accent", type: "button" }, "Jugar");
  const duckButton = el("button", { class: "btn btn-quiet", type: "button" }, "Agacharse");
  const status = el("p", { class: "meta", role: "status" });
  const retry = el("button", { class: "btn btn-quiet sm", type: "button", hidden: true, onclick: () => publish() }, "Reintentar");
  const input = el("input", { type: "text", id: "player", maxlength: "24", placeholder: "Tu nombre",
    autocomplete: "nickname", enterkeyhint: "done", value: name });
  const asked = el("label", { for: "player" });
  const form = el("form", { class: "naming appear", hidden: true }, asked,
    el("div", { class: "add" }, input, el("button", { class: "btn btn-accent", type: "submit" }, "Guardar")));
  const rename = el("button", { class: "reveal", type: "button", onclick: () => {
    asked.textContent = "Tu próximo puntaje sale con este nombre:";
    renaming = true;
    form.hidden = false;
    input.focus();
  } }, "Cambiar nombre");
  const places = el("ol", { class: "places" });
  const score = () => Math.min(MAX_SCORE, Math.floor(run.distance / 10));

  const isMe = (row) => row.name.toLowerCase() === name.toLowerCase();
  const ahead = (reached) => rivals.find((row) => row.score >= reached);
  const best = () => { goal.textContent = record ? `Tu récord: ${record}` : "Tu primera partida"; };
  const notice = (title, text, ...more) => {
    prompt.replaceChildren(el("b", {}, title), el("span", {}, text), ...more);
    prompt.className = `track-note${more.length ? " over" : ""}`;
    prompt.hidden = false;
  };

  function hear() {
    mute.replaceChildren(icon(sound.on ? "sound" : "muted"));
    mute.setAttribute("aria-pressed", sound.on);
  }

  function chase(reached) {
    const next = ahead(reached);
    if (next) goal.textContent = `A ${next.score - reached + 1} de pasar a ${next.name}`;
    else if (rivals.length) goal.textContent = "Vas primero 👑";
    else best();
  }

  function celebrate(text) {
    cheer.textContent = text;
    cheer.hidden = false;
    clearTimeout(cheering);
    cheering = setTimeout(() => { cheer.hidden = true; }, CHEER_FOR);
  }

  function advanced(before, reached) {
    const passed = rivals.filter((row) => row.score >= before && row.score < reached).pop(), level = levelAt(reached);
    if (passed) {
      celebrate(`¡Pasaste a ${passed.name}!`);
      sound.pass();
    } else if (record && before <= record && reached > record) {
      celebrate("¡Nuevo récord!");
      sound.pass();
    } else if (level > levelAt(before)) {
      celebrate(`Nivel ${level + 1}: más rápido`);
      sound.pass();
    } else if (Math.floor(reached / MILESTONE) > Math.floor(before / MILESTONE)) {
      sound.milestone();
      points.classList.remove("pop");
      void points.offsetWidth;
      points.classList.add("pop");
    }
    points.textContent = pad(reached);
    chase(reached);
  }

  function introduce() {
    rename.hidden = !name;
    status.textContent = name ? `Juegas como ${name}.` : "Juega y entras al ranking del grupo.";
    if (renaming) return;
    asked.textContent = `Hiciste ${unsent}. ¿Con qué nombre entras al ranking?`;
    form.hidden = Boolean(name) || !unsent;
  }

  function rank(rows, climbing) {
    const tops = new Map([...places.children].map((row) => [row.dataset.name, row.getBoundingClientRect().top]));
    const order = [...tops.keys()], was = order.findIndex((other) => other === name.toLowerCase()), at = rows.findIndex(isMe);
    rivals = rows.filter((row) => !isMe(row)).sort((a, b) => a.score - b.score);
    places.replaceChildren(...(rows.length ? rows.map((row, i) => el("li", { class: isMe(row) ? "me" : "", "data-name": row.name.toLowerCase() },
      el("span", { class: MEDALS[i] ? "medal" : "pos" }, MEDALS[i] || i + 1), el("span", { class: "x" }, row.name), el("b", {}, row.score)))
      : [el("li", {}, el("span", { class: "d" }, "Nadie ha jugado todavía. ¿Quién se anima?"))]));
    if (!climbing || at < 0 || (was >= 0 && was <= at)) return;
    heard.textContent = `Subiste al puesto ${at + 1}.`;
    if (matchMedia("(prefers-reduced-motion: reduce)").matches) return;
    [...places.children].forEach((row) => {
      const from = tops.get(row.dataset.name) ?? places.getBoundingClientRect().bottom, shift = from - row.getBoundingClientRect().top;
      if (shift) row.animate([{ transform: `translateY(${shift}px)` }, { transform: "none" }], { duration: CLIMB, easing: "cubic-bezier(0.23, 1, 0.32, 1)" });
    });
  }

  async function board(body) {
    const res = await fetch(`api/dino/${encodeURIComponent(d.board)}`, body
      ? { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) } : {});
    if (!res.ok) throw new Error(res.status);
    rank((await res.json()).rows, Boolean(body));
  }

  function call(typed) {
    renaming = false;
    name = typed;
    remember("name", name);
  }

  async function publish() {
    if (renaming && input.value.trim()) call(input.value.trim());
    if (!unsent || !name) return introduce();
    const sent = unsent;
    retry.hidden = true;
    try {
      await board({ name, score: sent });
      if (unsent === sent) unsent = 0;
      introduce();
    } catch {
      status.textContent = `No pude guardar tu puntaje de ${unsent}. Revisa tu internet.`;
      retry.hidden = false;
    }
  }

  const refresh = () => { if (!document.hidden && state !== "running") board().catch(() => {}); };

  function crash(obstacle) {
    state = "over";
    crashedAt = performance.now();
    run.ducking = false;
    const reached = score(), next = ahead(reached), beaten = reached > record, short = next ? next.score - reached + 1 : 0;
    unsent = Math.max(unsent, reached);
    cheer.hidden = true;
    scene.jolt();
    sound.crash();
    navigator.vibrate?.(60);
    if (beaten) {
      record = reached;
      remember("record", record);
    }
    best();
    const fate = obstacle.bird ? "Te bajó un pájaro" : "Te comiste un cactus";
    const gap = next ? `Te ${short === 1 ? "faltó" : "faltaron"} ${short} para pasar a ${next.name}.` : rivals.length ? "Vas primero en el grupo 👑" : "";
    const title = beaten ? "¡Nuevo récord!" : fate;
    notice(title, gap || (record > reached ? `Tu récord es ${record}.` : ""), el("strong", {}, reached));
    heard.textContent = `${title}${title.endsWith("!") ? "" : "."} Hiciste ${reached}. ${gap}`;
    label();
    publish();
  }

  function label() {
    jumpButton.textContent = { ready: "Jugar", running: "Saltar", paused: "Seguir", over: "Otra vez" }[state];
  }

  function leap() {
    run.rise = JUMP;
    scene.puff(5);
    sound.jump();
  }

  function jump() {
    sound.wake();
    if (state === "over" && performance.now() - crashedAt < RESTART_AFTER) return;
    if (state === "ready" || state === "over") run = newRun();
    if (state !== "running") {
      state = "running";
      prompt.hidden = true;
      heard.textContent = "";
      label();
      chase(score());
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
          if (run.rise > 0) sound.jump();
        }
        if (score() > before) advanced(before, score());
        if (hit) crash(hit);
      }
    } else owed = 0;
    last = now;
    scene.paint(run, state, rivals, now);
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
    if (e.target.closest?.(".ranking, .mute, .naming") || e.altKey || e.ctrlKey || e.metaKey) return;
    if (e.code === "ArrowDown") { e.preventDefault(); duck(true); }
    if (["Space", "ArrowUp", "Enter"].includes(e.code)) { e.preventDefault(); if (!e.repeat) jump(); }
  });
  document.addEventListener("keyup", (e) => { if (e.code === "ArrowDown") duck(false); });
  document.addEventListener("pointerup", () => { if (state === "running") sound.wake(); });
  document.addEventListener("visibilitychange", () => { if (document.hidden) pause(); else refresh(); });
  form.addEventListener("submit", (e) => {
    e.preventDefault();
    const typed = input.value.trim();
    if (!typed) return input.focus();
    call(typed);
    input.blur();
    introduce();
    publish();
  });

  show(head(d.t, d.g, "🦖"),
    el("section", { class: "card game", "aria-live": "off" },
      el("div", { class: "hud" }, goal, points, mute),
      el("div", { class: "stage" }, canvas, cheer, prompt),
      el("div", { class: "pad" }, duckButton, jumpButton), form, heard),
    el("section", { class: "card sec ranking" }, el("h2", {}, "Ranking del grupo"), places,
      el("div", { class: "player" }, status, retry, rename)));
  notice("Toca para jugar", "Cuidado con los cactus y los pájaros");
  best();
  hear();
  introduce();
  board().catch(() => { places.replaceChildren(el("li", {}, el("span", { class: "x" }, "No pude cargar el ranking. Revisa tu internet."))); });
  setInterval(refresh, REFRESH);
  requestAnimationFrame(frame);
}
