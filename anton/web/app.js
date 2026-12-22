// A WhatsApp group's pages (src/espol_bot/groups.py). The data rides in the URL's fragment (#d=<base64url of raw
// DEFLATE JSON>), so the server never sees it. k "config": a group admin turns Anton's roles on or off,
// adds others, corrects what it understood and picks its mode and color; «Guardar» posts that to /api/save/<box> on
// this same server, and Anton tells the group. k "page": a page Anton built for the group (calendar, list, checklist,
// quiz, table, text, people). k "dino": the game (dino.js), with the group's ranking at /api/dino/<board>.

import { dino } from "./dino.js?v=6";

const COLORS = ["#346BF1", "#CDB98A", "#D4A28C", "#C99AAE", "#B5A8D6", "#9FB4CC", "#9CBFA6", "#D9D3CA"];
const app = document.getElementById("app");

async function decode(payload) {
  const b64 = payload.replace(/-/g, "+").replace(/_/g, "/");
  const bytes = Uint8Array.from(atob(b64 + "===".slice((b64.length + 3) % 4)), (c) => c.charCodeAt(0));
  const stream = new Blob([bytes]).stream().pipeThrough(new DecompressionStream("deflate-raw"));
  return JSON.parse(await new Response(stream).text());
}

function el(tag, attrs = {}, ...kids) {
  const node = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (k === "class") node.className = v;
    else if (k.startsWith("on")) node.addEventListener(k.slice(2), v);
    else if (k === "bg") node.style.background = v;  // CSSOM: the CSP blocks style attributes
    else if (k === "w") node.style.width = v;
    else if (v !== false && v != null) node.setAttribute(k, v === true ? "" : v);
  }
  for (const kid of kids.flat()) if (kid != null && kid !== false) node.append(kid.nodeType ? kid : String(kid));
  return node;
}

function accent(hex) {
  const color = /^#[0-9a-f]{6}$/i.test(hex || "") ? hex : COLORS[0];
  const [r, g, b] = [1, 3, 5].map((i) => parseInt(color.slice(i, i + 2), 16) / 255);
  const lum = 0.2126 * r + 0.7152 * g + 0.0722 * b;
  const root = document.documentElement.style;
  root.setProperty("--accent", color);
  root.setProperty("--accent-2", `color-mix(in srgb, ${color} 85%, black)`);
  root.setProperty("--on-accent", lum > 0.55 ? "#000" : "#fff");
}

function show(...kids) {
  app.replaceChildren(...kids.filter(Boolean));
}

function head(title, group, icon) {
  return el("header", { class: "head" },
    el("div", { class: "isq", "aria-hidden": "true" }, icon),
    el("div", {}, el("h1", {}, title), group ? el("p", { class: "meta" }, group) : null));
}

const MONTHS = ["ene", "feb", "mar", "abr", "may", "jun", "jul", "ago", "sep", "oct", "nov", "dic"];

function calendar(items) {
  const today = new Date().toISOString().slice(0, 10);
  const sorted = [...items].sort((a, b) => String(a.date).localeCompare(String(b.date)));
  return el("ul", { class: "rows" }, sorted.map((it) => {
    const [y, m, d] = String(it.date || "").split("-").map(Number);
    const state = it.date === today ? " today" : it.date < today ? " past" : "";
    return el("li", {},
      el("div", { class: `date${state}` }, el("b", {}, d || "?"), el("span", {}, MONTHS[(m || 1) - 1] || "")),
      el("div", { class: "x" }, el("div", {}, it.text || ""),
        (it.time || it.detail) ? el("div", { class: "d" }, [it.time, it.detail].filter(Boolean).join(" · ")) : null));
  }));
}

function quiz(items) {
  let answered = 0, right = 0;
  const score = el("p", { class: "score" }, `0 de ${items.length}`);
  const qs = items.map((q, qi) => {
    const why = el("p", { class: "why", hidden: true }, q.why || "");
    const opts = (q.options || []).map((o, i) => el("button", {
      class: "opt", type: "button",
      onclick: () => {
        opts.forEach((b, j) => { b.disabled = true; if (j === q.answer) b.classList.add("ok"); });
        if (i !== q.answer) opts[i].classList.add("bad"); else right++;
        answered++;
        why.hidden = !q.why;
        score.textContent = `${right} de ${items.length}` + (answered === items.length ? " · ¡terminaste!" : "");
      },
    }, o));
    return el("div", { class: "q" }, el("p", {}, `${qi + 1}. ${q.question || ""}`), opts, why);
  });
  return [score, ...qs];
}

function section(s) {
  const items = Array.isArray(s.items) ? s.items : [];
  let body;
  if (s.type === "calendar") body = calendar(items);
  else if (s.type === "quiz") body = quiz(items);
  else if (s.type === "checklist") {
    const done = items.filter((it) => it.done).length;
    const tally = items.length ? el("div", { class: "tally" },
      el("div", { class: "bar" }, el("i", { w: `${(100 * done) / items.length}%` })), el("span", {}, `${done} de ${items.length}`)) : null;
    body = [tally, el("ul", { class: "rows" }, items.map((it) => el("li", {},
      el("span", { class: `dot${it.done ? " on" : ""}`, "aria-hidden": "true" }),
      el("div", { class: "x" }, el("div", {}, it.text || ""), it.who ? el("div", { class: "d" }, it.who) : null))))];
  } else if (s.type === "table") {
    const cols = s.columns || [], rows = s.rows || [];
    const numeric = cols.map((_, i) => rows.some((r) => String(r?.[i] ?? "").trim())
      && rows.every((r) => /^[\s$€%+\-.,:\d]*$/.test(String(r?.[i] ?? ""))));
    const cell = (tag, c, i) => el(tag, numeric[i] ? { class: "n" } : {}, c);
    body = el("div", { class: "tbl" }, el("table", {}, el("thead", {}, el("tr", {}, cols.map((c, i) => cell("th", c, i)))),
      el("tbody", {}, rows.map((r) => el("tr", {}, (r || []).map((c, i) => cell("td", c, i)))))));
  } else if (s.type === "text") {
    body = el("p", { class: "intro" }, s.text || "");
  } else {
    body = el("ul", { class: "rows" }, items.map((it) => el("li", {}, el("div", { class: "x" },
      el("div", {}, s.type === "people" ? el("b", {}, it.name || "") : (it.text || "")),
      (it.detail || it.note) ? el("div", { class: "d" }, it.detail || it.note) : null))));
  }
  return el("section", { class: "card sec" }, s.title ? el("h2", {}, s.title) : null, body);
}

function page(d) {
  document.title = d.t || "Anton";
  show(head(d.t || "", d.g, "✦"),
    d.i ? el("section", { class: "card" }, el("p", { class: "intro" }, d.i)) : null,
    ...(d.s || []).map(section));
}

function toggle(on, label, onchange) {
  const btn = el("button", { class: "tg", type: "button", role: "switch", "aria-checked": String(on), "aria-label": label,
    onclick: () => { const v = btn.getAttribute("aria-checked") !== "true"; btn.setAttribute("aria-checked", String(v)); onchange?.(v); } });
  return btn;
}

function config(d) {
  document.title = "Mis cargos";
  const roles = (d.roles || []).map((r) => ({ ...r }));
  const added = [];
  let mode = d.mode === "yolo" ? "yolo" : "normal", color = d.c;
  const list = el("div", {});
  const row = (r) => el("div", { class: "sw" }, el("div", { class: "x" }, el("div", {}, r.t), r.n ? el("div", { class: "n" }, r.n) : null),
    toggle(r.on, r.t, (v) => { r.on = v; }));
  roles.forEach((r) => list.append(row(r)));
  const input = el("input", { type: "text", placeholder: "Otro cargo, por ejemplo: avisar cumpleaños", maxlength: "120",
    enterkeyhint: "done" });
  const addRole = () => {
    const t = input.value.trim();
    if (!t) return input.focus();
    const r = { t, on: true, n: "" };
    added.push(t);
    list.append(row(r));
    input.value = "";
  };
  input.addEventListener("keydown", (e) => { if (e.key === "Enter") { e.preventDefault(); addRole(); } });
  const fix = el("textarea", { placeholder: "Lo que entendí mal del grupo, en tus palabras", maxlength: "500" });
  const swatches = el("div", { class: "colors" }, COLORS.map((c) => el("button", {
    class: "color", type: "button", bg: c, "aria-label": `Color ${c}`, "aria-pressed": String(c.toLowerCase() === String(color).toLowerCase()),
    onclick: (e) => { color = c; accent(c); swatches.querySelectorAll(".color").forEach((b) => b.setAttribute("aria-pressed", String(b === e.currentTarget))); },
  })));
  const err = el("p", { class: "err", hidden: true });
  const save = el("button", { class: "btn btn-accent block", type: "button", onclick: async () => {
    if (!d.box) { err.textContent = "Este enlace ya no guarda: pídele a Anton uno nuevo."; err.hidden = false; return; }
    save.disabled = true; err.hidden = true;
    const body = { kind: "group", roles: roles.map((r) => ({ t: r.t, on: r.on })), add: added, fix: fix.value.trim(), mode, color };
    try {
      const res = await fetch(`api/save/${encodeURIComponent(d.box)}`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
      if (!res.ok) throw new Error(res.status);
      app.replaceChildren(el("section", { class: "card done-msg" }, el("h2", {}, "Listo ✅"),
        el("p", {}, "Anton ya lo tiene y se lo cuenta al grupo. Puedes cerrar esta página.")));
    } catch {
      save.disabled = false; err.textContent = "No se pudo guardar. Revisa tu conexión e inténtalo otra vez."; err.hidden = false;
    }
  } }, "Guardar");
  show(head("Mis cargos", d.g, "⚙"),
    d.brain ? el("section", { class: "card sec" }, el("h2", {}, "Lo que entendí del grupo"), el("p", { class: "brain" }, d.brain)) : null,
    el("section", { class: "card sec" }, el("h2", {}, "De qué me encargo"), list,
      el("div", { class: "add" }, input, el("button", { class: "btn btn-quiet", type: "button", onclick: addRole }, "Agregar"))),
    el("section", { class: "card sec" }, el("h2", {}, "¿Entendí algo mal?"), fix),
    el("section", { class: "card sec" }, el("div", { class: "sw" }, el("div", { class: "x" }, el("div", {}, "Modo yolo"),
      el("div", { class: "n" }, "Hago las cosas sin preguntar y les cuento después.")),
      toggle(mode === "yolo", "Modo yolo", (v) => { mode = v ? "yolo" : "normal"; }))),
    el("section", { class: "card sec" }, el("h2", {}, "Color de mis páginas"), swatches),
    save, err);
}

async function main() {
  const payload = new URLSearchParams(location.hash.slice(1)).get("d");
  history.replaceState(null, "", location.pathname);
  if (!payload) {
    app.replaceChildren(el("section", { class: "card done-msg" }, el("h2", {}, "Anton"), el("p", {}, "Este enlace llega desde un mensaje de Anton en WhatsApp.")));
    return;
  }
  try {
    const d = await decode(payload);
    accent(d.c);
    if (d.k === "dino") dino(d, { el, show, head });
    else (d.k === "config" ? config : page)(d);
  } catch {
    app.replaceChildren(el("section", { class: "card done-msg" }, el("h2", {}, "No pude abrir esta página"), el("p", {}, "Pídele a Anton que te la mande otra vez.")));
  }
}

main();
