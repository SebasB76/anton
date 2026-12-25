import { PHASES, blend } from "./dino-scene.js?v=11";
import { scoreboard, speaker, world } from "./game.js?v=11";
import { lettering, lettersReady, livingScene, pixelEmoji } from "./pixels.js?v=11";
import { count, el, message, show } from "./ui.js?v=11";

const LEVELS = [
  { from: 0, near: 0.4, far: 1.5, seconds: 10 },
  { from: 5, near: 0.22, far: 0.9, seconds: 9 },
  { from: 10, near: 0.12, far: 0.5, seconds: 8 },
  { from: 16, near: 0.06, far: 0.32, seconds: 7 },
  { from: 24, near: 0.02, far: 0.18, seconds: 6 },
];
const ERA = new Date().getFullYear() + 8, TRIES = 80;
const NEXT_AFTER = 1500, RESTART_AFTER = 450, HURRY = 3;
const [DUSK, NIGHT, DAWN] = PHASES, SUNSET = 0.6;
const SMALL_WORDS = new Set(["los", "las", "del", "una", "que", "the", "por"]);
const TUNES = {
  right: [[660, 660, 0, 0.07, "square"], [990, 990, 0.08, 0.1, "square"]],
  level: [[660, 660, 0, 0.07, "square"], [880, 880, 0.08, 0.07, "square"], [1320, 1320, 0.16, 0.16, "square"]],
  wrong: [[210, 55, 0, 0.3, "sawtooth"]],
};

const RIGHT = ["¡De ley!", "¡De una!", "¡Qué bestia!", "¡Bacán!", "¡Eres un duro!", "¡Así es, ve!"];
const WRONG = ["¡Chuta!", "¡Qué foco!", "¡Te fuiste!", "¡Nooo, ve!"];

const pick = (list) => list[Math.floor(Math.random() * list.length)];
const levelAt = (score) => LEVELS.findLastIndex((level) => score >= level.from);
const distance = (a, b) => Math.abs(Math.log((ERA - a.year) / (ERA - b.year)));
const words = (card) => card.name.toLowerCase().split(/[^\p{L}\d]+/u).filter((word) => word.length > 2 && !SMALL_WORDS.has(word));
const alike = (a, b) => words(a).some((word) => words(b).includes(word));
const written = (year) => (year < 0 ? `${-year} a. C.` : year < 1000 ? `${year} d. C.` : String(year));

function deal(deck, used, level) {
  let fresh = deck.filter((card) => !used.has(card));
  if (fresh.length < TRIES) {
    used.clear();
    fresh = deck;
  }
  const fits = (a, b) => a.year !== b.year && !alike(a, b);
  for (let i = 0; i < TRIES; i++) {
    const a = pick(fresh), near = fresh.filter((b) => fits(a, b) && distance(a, b) >= level.near && distance(a, b) <= level.far);
    if (near.length) return [a, pick(near)];
  }
  const a = pick(fresh);
  return [a, pick(fresh.filter((b) => fits(a, b)))];
}

function skyAt(spent, view) {
  const colors = spent < SUNSET ? blend(DAWN, DUSK, spent / SUNSET) : blend(DUSK, NIGHT, (spent - SUNSET) / (1 - SUNSET));
  return { ...colors, discX: 200, disc: DAWN.disc, discY: view.h * 0.2 + (view.ground + 24 - view.h * 0.2) * spent };
}

export async function older(d) {
  document.title = d.t;
  let deck;
  try {
    await lettersReady();
    const res = await fetch("older.json?v=11");
    if (!res.ok) throw new Error(res.status);
    deck = (await res.json()).map(([mark, name, what, year, note]) => ({ mark, name, what, year, note }));
  } catch {
    return message("anton-oops", "No pude cargar el juego", "Revisa tu internet y vuelve a tocar el botón.");
  }

  const used = new Set();
  let state = "ready", score = 0, pair = [], timer = 0, changedAt = 0;
  const sound = speaker(), ranking = scoreboard(d, { playing: () => state === "asking" || state === "right", hint: "Tu primera partida" });
  const points = el("div", { class: "points" }), goal = el("span", { class: "goal" }, ranking.rest());
  const canvas = el("canvas", { class: "view", "aria-hidden": "true" });
  let began = 0, lasts = 0, spent = 0;
  const said = el("div", { class: "verdict", role: "status" });
  const versus = el("div", { class: "signs" });
  const again = el("button", { class: "big", type: "button", hidden: true, onclick: () => {
    if (performance.now() - changedAt < RESTART_AFTER) return;
    score = 0;
    tally();
    ask();
  } }, "Jugar otra vez");

  const say = (title, text, tone = "") => {
    said.className = `verdict ${tone}`;
    said.replaceChildren(el("b", {}, title), el("span", {}, text));
  };

  function enter(next) {
    state = next;
    changedAt = performance.now();
    clearTimeout(timer);
  }

  const tally = () => points.replaceChildren(lettering("b", String(score), { size: 22 }));

  function countdown(seconds) {
    began = Date.now();
    lasts = seconds * 1000;
    spent = 0;
    const asked = changedAt;
    let warned = 0;
    const tick = () => {
      if (state !== "asking" || changedAt !== asked) return;
      const left = began + lasts - Date.now();
      if (left <= 0) return answer(-1);
      const seconds = Math.ceil(left / 1000);
      if (seconds <= HURRY && seconds !== warned) say(`${seconds === 1 ? "Queda" : "Quedan"} ${seconds}`, "Ya cae la noche.", "bad");
      warned = seconds;
      timer = setTimeout(tick, Math.min(left, 100));
    };
    if (seconds) tick();
  }

  function sky(view) {
    if (state === "asking") spent = Math.min(1, (Date.now() - began) / lasts);
    return skyAt(spent, view);
  }

  function ask() {
    const first = score === 0;
    pair = deal(deck, used, LEVELS[levelAt(score)]);
    pair.forEach((card) => used.add(card));
    versus.replaceChildren(...pair.map((card, i) => el("button", { class: "post", type: "button", onclick: () => tap(i) },
      pixelEmoji(card.mark), el("span", { class: "board" }, el("b", {}, card.name), el("span", { class: "d" }, card.what), el("span", { class: "year" })))));
    again.hidden = true;
    say("Toca la más antigua", first ? "Un error y se acaba." : "Antes de que caiga la noche.");
    enter(first ? "ready" : "asking");
    goal.textContent = first ? ranking.rest() : ranking.goal(score);
    countdown(first ? 0 : LEVELS[levelAt(score)].seconds);
  }

  function tap(i) {
    sound.wake();
    if (state === "ready" || state === "asking") answer(i);
    else if (state === "right" && performance.now() - changedAt > RESTART_AFTER) ask();
  }

  function answer(chosen) {
    const first = pair[0].year < pair[1].year ? 0 : 1, right = chosen === first;
    const [old, late] = [pair[first], pair[1 - first]], years = count(late.year - old.year, "año", "años");
    [...versus.children].forEach((option, i) => {
      option.classList.add(i === first ? "ok" : i === chosen ? "bad" : "off");
      option.querySelector(".year").replaceChildren(lettering("span", written(pair[i].year), { color: i === first ? "#a9dba6" : "#ffe9cf" }));
    });
    if (right) return advance(old, years);
    enter("over");
    sound.play(...TUNES.wrong);
    navigator.vibrate?.(60);
    versus.querySelectorAll("button").forEach((option) => option.setAttribute("aria-disabled", "true"));
    const { beaten, gap } = ranking.finish(score), note = old.note || late.note;
    say(beaten ? `¡Nuevo récord: ${score}!` : chosen < 0 ? "Te cayó la noche" : pick(WRONG),
      [note || `${old.name} fue primero, por ${years}.`, beaten ? "" : `Hiciste ${score}.`, gap].filter(Boolean).join(" "), beaten ? "ok" : "bad");
    goal.textContent = ranking.rest();
    again.hidden = false;
    again.scrollIntoView({ block: "nearest" });
  }

  function advance(old, years) {
    const before = score++, passed = ranking.passed(before, score), level = levelAt(score);
    enter("right");
    tally();
    goal.textContent = ranking.goal(score);
    const leveled = level > levelAt(before);
    sound.play(...(passed || leveled ? TUNES.level : TUNES.right));
    say(passed ? `¡Pasaste a ${passed.name}!` : leveled ? `Nivel ${level + 1}: ${LEVELS[level].seconds} segundos` : pick(RIGHT),
      `${old.name}, por ${years}.`, "ok");
    timer = setTimeout(ask, NEXT_AFTER);
  }

  document.addEventListener("keydown", (e) => {
    if (e.target.closest?.(".ranking, .mute, .naming") || e.altKey || e.ctrlKey || e.metaKey || e.repeat) return;
    if (e.code === "ArrowLeft") tap(0);
    if (e.code === "ArrowRight") tap(1);
  });

  world("", DAWN);
  show(el("section", { class: "scene" }, canvas, el("header", { class: "top" }, lettering("h1", d.t), points),
    el("div", { class: "under" }, goal, sound.mute), versus),
  el("section", { class: "play" }, said, again, ranking.form, ranking.heard), ranking.section);
  livingScene(canvas, sky);
  tally();
  ask();
}
