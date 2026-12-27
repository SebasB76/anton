import { PHASES } from "./dino-scene.js?v=11";
import { call, naming, playerName, remember, remembered, world } from "./game.js?v=11";
import { coat, lettering, lettersReady, pixelEmoji, strip } from "./pixels.js?v=11";
import { count, el, message, show } from "./ui.js?v=11";

const IN_COMMON = 3, SPICY_FROM = 3, LEAST = 38, CROWD = 5, YOU = "\u0000";
const [DUSK, NIGHT, DAWN] = PHASES;
const LAMPLIT = { ...DUSK, top: "#1c0d1f", low: "#7a3145", far: "#4a1d38", near: "#33142c", ground: "#1d0d1c", grain: "#6b3346", cloud: "#5a2740", disc: "#ffd9a0", discY: 66, stars: 0.7 };
const ALONE = ["Solo tú, qué foco", "Nadie más, loco", "Te quedaste solo"];
const pick = (list) => list[Math.floor(Math.random() * list.length)];

function device() {
  const id = remembered("device") || crypto.randomUUID();
  remember("device", id);
  return id;
}

export async function rather(d) {
  document.title = d.t;
  const spicy = d.deck === "spicy", path = `picks/${encodeURIComponent(d.board)}`, done = `picks-${d.board}`;
  let questions, picks = {}, name = playerName(), at = "", busy = false, waiting = 0;
  try {
    const res = await fetch("rather.json?v=11");
    if (!res.ok) throw new Error(res.status);
    await lettersReady();
    questions = (await res.json())[d.deck];
    picks = (await call(path)).picks;
  } catch {
    return message("anton-oops", "No pude cargar el juego", "Revisa tu internet y vuelve a tocar el botón.");
  }
  const order = Object.keys(questions), answered = new Set(remembered(done).split(",").filter((id) => id in questions));
  const isMe = (who) => who.toLowerCase() === name.toLowerCase();

  const goal = el("p", { class: "goal" });
  const said = el("div", { class: "verdict", role: "status" });
  const versus = el("div", { class: "arena" }), skies = [spicy ? LAMPLIT : DAWN, NIGHT].map((colors) => ({ ...colors, discX: 352, discY: 112 }));
  const next = el("button", { class: "big", type: "button", hidden: true, onclick: () => ask() }, "Siguiente");
  const restart = el("button", { class: "big", type: "button", hidden: true, onclick: () => {
    answered.clear();
    remember(done, "");
    ask();
  } }, "Empezar de nuevo");
  const alike = el("ol", { class: "places" });
  const about = el("p", { class: "meta" });
  const { form, asked, input } = naming("voter", (typed) => {
    name = typed;
    form.hidden = true;
    introduce();
    send(waiting);
  });

  const say = (title, text = "") => said.replaceChildren(el("b", {}, title), el("span", {}, text));

  function introduce() {
    about.textContent = spicy ? `Nadie ve qué elegiste. Los porcentajes salen desde ${SPICY_FROM} votos.`
      : name ? `Eliges como ${name}. El grupo ve lo que eliges.` : "El grupo ve lo que eliges.";
  }

  function ask() {
    at = order.find((id) => !answered.has(id)) || "";
    next.hidden = true;
    restart.hidden = Boolean(at);
    versus.hidden = !at;
    goal.textContent = at ? `${answered.size + 1} de ${order.length}` : "";
    if (!at) return say(`Ya elegiste en las ${order.length}`, spicy ? "Pásale el juego a quien falta." : "Abajo ves con quién coincides más.");
    say("Toca una", "No vale decir «ninguna».");
    versus.classList.remove("counted");
    versus.replaceChildren(...questions[at].map(([mark, text], i) => el("button", { class: "side", type: "button", onclick: () => choose(i) },
      strip(skies[i], 250, i * 700), el("b", {}, text), el("span", { class: "result" }),
      el("span", { class: "ground" }, pixelEmoji(mark, 22, 4)))));
  }

  function choose(i) {
    if (busy || answered.has(at)) return;
    waiting = i;
    versus.querySelectorAll(".side").forEach((side, j) => side.classList.toggle("mine", j === i));
    if (spicy || name) return send(i);
    asked.textContent = "¿Con qué nombre votas?";
    said.hidden = true;
    form.hidden = false;
    input.focus();
  }

  async function send(i) {
    if (busy) return;
    busy = true;
    said.hidden = false;
    const sides = [...versus.querySelectorAll(".side")];
    try {
      picks = (await call(path, { question: at, pick: i, ...(spicy ? { device: device() } : { name }) })).picks;
    } catch {
      sides[i].classList.remove("mine");
      return say("No pude guardar lo que elegiste", "Revisa tu internet y toca otra vez.");
    } finally {
      busy = false;
    }
    answered.add(at);
    remember(done, [...answered].join(","));
    reveal(sides, i);
    match();
    next.hidden = false;
    next.focus({ preventScroll: true });
    next.scrollIntoView({ block: "nearest" });
  }

  function reveal(sides, mine) {
    const { names, counts = names?.map((side) => side.length) } = picks[at] || {};
    sides.forEach((side) => side.setAttribute("aria-disabled", "true"));
    if (!counts) return say("Listo, quedó anotado", `Los porcentajes salen cuando haya ${SPICY_FROM} votos.`);
    const total = counts[0] + counts[1], share = Math.round((counts[0] / total) * 100), shares = [share, 100 - share];
    versus.classList.add("counted");
    sides.forEach((side, i) => {
      side.style.flexGrow = Math.max(LEAST, Math.min(100 - LEAST, shares[i]));
      side.querySelector(".result").replaceChildren(lettering("strong", `${shares[i]}%`, { size: 24 }));
      const crowd = names?.[i] || Array.from({ length: counts[i] }, (_, n) => (i === mine && !n ? YOU : "")), hidden = crowd.length - CROWD;
      side.querySelector(".ground").append(el("span", { class: "crowd" }, crowd.slice(0, CROWD).map((who) => {
        const you = who === YOU || isMe(who);
        return el("span", { class: "voter", vars: { flag: you ? "#ffe9cf" : who ? coat(who) : "#8d7f97" } },
          who ? el("i", {}, you ? "Tú" : who) : null, el("span", { class: "pole" }));
      }), hidden > 0 ? el("i", {}, `+${hidden}`) : null));
    });
    if (total === 1) return say("Eres el primero en elegir", "Falta el resto del grupo.");
    const [ours, theirs] = [counts[mine], counts[1 - mine]];
    say(ours === 1 ? pick(ALONE) : ours > theirs ? "Vas con la mayoría" : ours < theirs ? "Son pocos, pero son" : "Grupo dividido", `Van ${count(total, "voto", "votos")}.`);
  }

  function match() {
    const together = new Map();
    for (const { names } of Object.values(picks)) {
      const mine = names?.findIndex((side) => side.some(isMe)) ?? -1;
      if (mine < 0) continue;
      names.forEach((side, i) => side.filter((who) => !isMe(who)).forEach((who) => {
        const pair = together.get(who) || { same: 0, both: 0 };
        together.set(who, { same: pair.same + (i === mine), both: pair.both + 1 });
      }));
    }
    const rows = [...together].filter(([, pair]) => pair.both >= IN_COMMON)
      .map(([who, pair]) => ({ who, both: pair.both, share: Math.round((pair.same / pair.both) * 100) })).sort((a, b) => b.share - a.share || b.both - a.both);
    alike.replaceChildren(...(rows.length ? rows.map((row) => el("li", {},
      el("span", { class: "x" }, row.who, el("span", { class: "d" }, ` en ${row.both} preguntas`)), el("b", {}, `${row.share} %`)))
      : [el("li", {}, el("span", { class: "d" }, `Aparece cuando tú y alguien más hayan elegido en las mismas ${IN_COMMON} preguntas.`))]));
  }

  world(spicy ? "lamplit" : "", { top: skies[0].top, ground: skies[1].ground });
  show(el("header", { class: "top" }, lettering("h1", d.t.replace(" Lámpara", "")), goal, spicy ? el("span", { class: "lamp" }, pixelEmoji("💡", 16, 3)) : null),
    versus, el("section", { class: "play" }, said, form, next, restart, about),
    spicy ? null : el("section", { class: "list" }, el("h2", {}, "Con quién coincides"), alike));
  introduce();
  match();
  ask();
}
