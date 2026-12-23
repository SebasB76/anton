import { surround } from "./dino-scene.js?v=11";
import { el, icon } from "./ui.js?v=11";

const REFRESH = 10000, CLIMB = 420, MEDALS = ["🥇", "🥈", "🥉"];

export function remembered(key) {
  try { return localStorage.getItem(`anton-${key}`) || ""; } catch { return ""; }
}

export function remember(key, value) {
  try { localStorage.setItem(`anton-${key}`, value); } catch { return; }
}

export function world(name, colors) {
  document.body.className = `world ${name}`;
  document.querySelector('meta[name="theme-color"]').content = colors.top;
  surround(colors);
}

export const playerName = () => remembered("name") || remembered("dino-name");

export async function call(path, body) {
  const res = await fetch(`api/${path}`, body
    ? { method: "POST", keepalive: true, headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) } : {});
  if (!res.ok) throw new Error(res.status);
  return res.json();
}

export function speaker() {
  let audio = null, on = (remembered("sound") || remembered("dino-sound")) !== "off";
  const note = ([from, to, start, lasts, type]) => {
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
  const wake = () => {
    if (!on || !window.AudioContext) return;
    audio ??= new AudioContext();
    if (audio.state === "suspended") audio.resume().catch(() => {});
  };
  const hear = () => {
    mute.replaceChildren(icon(on ? "sound" : "muted"));
    mute.setAttribute("aria-pressed", on);
  };
  const mute = el("button", { class: "mute", type: "button", "aria-label": "Sonido", onclick: () => {
    on = !on;
    remember("sound", on ? "on" : "off");
    wake();
    hear();
  } });
  hear();
  return { mute, wake, play: (...notes) => { if (on && audio?.state === "running") notes.forEach(note); } };
}

export function naming(id, onName) {
  const input = el("input", { type: "text", id, maxlength: "24", placeholder: "Tu nombre",
    autocomplete: "nickname", enterkeyhint: "done", value: playerName() });
  const asked = el("label", { for: id });
  const form = el("form", { class: "naming appear", hidden: true, onsubmit: (e) => {
    e.preventDefault();
    const typed = input.value.trim();
    if (!typed) return input.focus();
    remember("name", typed);
    input.blur();
    onName(typed);
  } }, asked, el("div", { class: "add" }, input, el("button", { class: "btn btn-accent", type: "submit" }, "Guardar")));
  return { form, asked, input };
}

export function scoreboard(d, { playing, hint }) {
  let name = playerName(), unsent = 0, renaming = false, rivals = [], record = Number(remembered(`${d.k}-record`)) || 0;
  const heard = el("p", { class: "sr-only", role: "status" });
  const status = el("p", { class: "meta", role: "status" });
  const places = el("ol", { class: "places" });
  const retry = el("button", { class: "btn btn-quiet sm", type: "button", hidden: true, onclick: () => publish() }, "Reintentar");
  const { form, asked, input } = naming("player", (typed) => {
    renaming = false;
    name = typed;
    introduce();
    publish();
  });
  const rename = el("button", { class: "reveal", type: "button", onclick: () => {
    asked.textContent = "Tu próximo puntaje sale con este nombre:";
    renaming = true;
    form.hidden = false;
    input.focus();
  } }, "Cambiar nombre");

  const isMe = (row) => row.name.toLowerCase() === name.toLowerCase();
  const ahead = (reached) => rivals.find((row) => row.score >= reached);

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

  const board = async (body) => rank((await call(`scores/${encodeURIComponent(d.board)}`, body)).rows, Boolean(body));

  async function publish() {
    if (renaming && input.value.trim()) {
      renaming = false;
      name = input.value.trim();
      remember("name", name);
    }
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

  const refresh = () => { if (!document.hidden && !playing()) board().catch(() => {}); };

  introduce();
  board().catch(() => { places.replaceChildren(el("li", {}, el("span", { class: "x" }, "No pude cargar el ranking. Revisa tu internet."))); });
  setInterval(refresh, REFRESH);
  document.addEventListener("visibilitychange", refresh);

  return {
    form, heard,
    section: el("section", { class: "list ranking" }, el("h2", {}, "Ranking del grupo"), places,
      el("div", { class: "player" }, status, retry, rename)),
    get rivals() { return rivals; },
    get record() { return record; },
    passed: (before, reached) => rivals.filter((row) => row.score >= before && row.score < reached).pop(),
    goal(reached) {
      const next = ahead(reached);
      if (next) return `A ${next.score - reached + 1} de pasar a ${next.name}`;
      if (rivals.length) return "Vas primero 👑";
      return record ? `Tu récord: ${record}` : hint;
    },
    rest: () => (record ? `Tu récord: ${record}` : hint),
    finish(reached) {
      const next = ahead(reached), beaten = reached > record, short = next ? next.score - reached + 1 : 0;
      unsent = Math.max(unsent, reached);
      if (beaten) {
        record = reached;
        remember(`${d.k}-record`, record);
      }
      publish();
      const gap = next ? `Te ${short === 1 ? "faltó" : "faltaron"} ${short} para pasar a ${next.name}.`
        : rivals.length && reached ? "Vas primero en el grupo 👑" : "";
      return { beaten, gap: gap || (record > reached ? `Tu récord es ${record}.` : "") };
    },
  };
}
