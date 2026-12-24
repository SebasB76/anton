import { quiz } from "./quiz.js?v=11";
import { count, el, head, icon, rich, show } from "./ui.js?v=11";

const DAY = 86400000, NAV_FROM = 4;
const TYPES = ["calendar", "checklist", "quiz", "table", "people", "list", "text"];
const EMPTY = {
  calendar: "Todavía no hay fechas.", checklist: "Todavía no hay nada en la lista.", quiz: "Todavía no hay preguntas.",
  table: "Todavía no hay datos.", people: "Todavía no hay nadie aquí.", list: "Todavía no hay nada aquí.",
};
const AMOUNT = /^[\s$€%+\-.,:\d]*$/;

const words = (date, options) => date.toLocaleDateString("es-EC", options);
const capital = (text) => text.charAt(0).toUpperCase() + text.slice(1);

function local(date) {
  const [, y, m, d] = String(date || "").match(/^(\d{4})-(\d{1,2})-(\d{1,2})(?!\d)/)?.map(Number) || [];
  const at = new Date(y, m - 1, d);
  return at.getMonth() === m - 1 && at.getDate() === d ? at : null;
}

function minutes(time) {
  const [, hour, minute, half] = String(time || "").trim().match(/^(\d{1,2})(?:[:.h](\d{2}))?\s*(?:([ap])\.?\s?m\b)?/i) || [];
  if (!hour) return NaN;
  return ((half ? hour % 12 : Number(hour)) + (/p/i.test(half) ? 12 : 0)) * 60 + Number(minute || 0);
}

function byTime(day) {
  return day.some((item) => Number.isNaN(minutes(item.time))) ? day : day.sort((a, b) => minutes(a.time) - minutes(b.time));
}

function away(days) {
  if (days < 0) return "";
  if (days < 2) return ["Hoy", "Mañana"][days];
  return days < 14 ? `En ${days} días` : days < 60 ? `En ${Math.round(days / 7)} semanas` : "";
}

function event(item, next) {
  const { at, days } = item, state = days === 0 ? " today" : days < 0 ? " past" : "";
  const detail = [item.time, item.detail].filter(Boolean).join(" · ");
  return el("li", {},
    el("div", { class: `date${state}` }, at ? [el("span", {}, words(at, { weekday: "short" }).replace(".", "")), el("b", {}, at.getDate())]
      : el("span", {}, item.date || "Sin fecha")),
    el("div", { class: "x" }, el("div", {}, rich(item.text)), detail ? el("div", { class: "d" }, rich(detail)) : null),
    away(days) ? el("span", { class: `away${next ? " next" : ""}` }, away(days)) : null);
}

function months(items, next) {
  const groups = new Map();
  items.forEach((item) => {
    const name = item.at ? words(item.at, { month: "long", year: item.at.getFullYear() === new Date().getFullYear() ? undefined : "numeric" }) : "Sin fecha";
    groups.set(name, [...(groups.get(name) || []), item]);
  });
  return [...groups].map(([name, group]) => [el("h3", { class: "month" }, capital(name)),
    el("ul", { class: "rows" }, group.map((item) => event(item, item === next)))]);
}

function calendar(items) {
  const today = new Date().setHours(0, 0, 0, 0);
  const days = new Map();
  items.forEach((item) => {
    const at = local(item.date);
    const key = at ? at.getTime() : Infinity;
    days.set(key, [...(days.get(key) || []), { ...item, at, days: at ? Math.round((at - today) / DAY) : NaN }]);
  });
  const dated = [...days].sort(([a], [b]) => (a < b ? -1 : 1)).flatMap(([, day]) => byTime(day));
  const past = dated.filter((item) => item.days < 0), coming = dated.filter((item) => !(item.days < 0));
  return [coming.length ? months(coming, coming[0]) : el("p", { class: "d" }, "Ya pasó todo lo de esta lista."),
    past.length ? el("details", { class: "more", open: !coming.length }, el("summary", {}, `Lo que ya pasó (${past.length})`, icon("down")),
      months(past)) : null];
}

function checklist(items) {
  const done = items.filter((item) => item.done), left = items.filter((item) => !item.done);
  const row = (item) => el("li", { class: item.done ? "done" : "" },
    el("span", { class: `dot${item.done ? " on" : ""}`, "aria-hidden": "true" }, item.done ? icon("check") : null),
    el("div", { class: "x" }, item.done ? el("span", { class: "sr-only" }, "Listo: ") : null, rich(item.text)),
    item.who ? el("span", { class: "chip" }, item.who) : null);
  return [el("div", { class: "tally" },
    el("div", { class: "bar", "aria-hidden": "true" }, el("i", { vars: { part: done.length / items.length } })),
    el("span", {}, left.length ? `${done.length} de ${items.length} listos` : "¡Todo listo!")),
  el("ul", { class: "rows" }, [...left, ...done].map(row))];
}

function table(s) {
  const cols = s.columns || [], rows = s.rows || [];
  const numeric = cols.map((_, i) => rows.some((r) => String(r?.[i] ?? "").trim()) && rows.every((r) => AMOUNT.test(String(r?.[i] ?? ""))));
  const cell = (tag, c, i) => el(i || tag === "th" ? tag : "th", { class: numeric[i] ? "n" : null, scope: tag === "th" ? "col" : i ? null : "row" }, rich(c));
  return el("div", { class: "tbl", tabindex: "0", role: "region", "aria-label": s.title || "Tabla" },
    el("table", {}, el("thead", {}, el("tr", {}, cols.map((c, i) => cell("th", c, i)))),
      el("tbody", {}, rows.map((r) => el("tr", {}, (r || []).map((c, i) => cell("td", c, i)))))));
}

function people(items) {
  const hue = (name) => [...name].reduce((sum, c) => sum + c.codePointAt(0), 0) % 5;
  const initials = (name) => name.replace(/^(profe|prof|sr|sra|dr|dra|lic|ing)\.?\s+/i, "").split(/\s+/).slice(0, 2).map((w) => [...w][0] || "").join("").toUpperCase();
  return el("ul", { class: "rows" }, items.map((item) => {
    const name = String(item.name || item.text || ""), note = item.note || item.detail;
    return el("li", {}, el("span", { class: `face k${hue(name)}`, "aria-hidden": "true" }, initials(name)),
      el("div", { class: "x" }, el("b", {}, name), note ? el("div", { class: "d" }, rich(note)) : null));
  }));
}

function list(items) {
  return el("ul", { class: "rows" }, items.map((item) => el("li", {}, el("div", { class: "x" }, el("div", {}, rich(item.text)),
    item.detail || item.note ? el("div", { class: "d" }, rich(item.detail || item.note)) : null))));
}

function section(s, at) {
  const type = TYPES.includes(s.type) ? s.type : "list";
  const items = (Array.isArray(s.items) ? s.items : []).filter(Boolean).map((item) => (typeof item === "object" ? item : { text: item }));
  const filled = type === "text" ? s.text : type === "table" ? s.rows?.length : items.length;
  const body = !filled ? el("p", { class: "d" }, EMPTY[type] || "") : type === "text" ? el("p", { class: "intro" }, rich(s.text))
    : { calendar, checklist, quiz, people, list, table: () => table(s) }[type](items);
  return el("section", { class: `card sec ${type}`, id: `s${at}` },
    s.title ? el("h2", { tabindex: "-1" }, s.title, type === "quiz" && items.length > 1 ? el("span", { class: "d" }, count(items.length, "pregunta", "preguntas")) : null) : null, body);
}

function safe(s, at) {
  try {
    return section(s, at);
  } catch {
    return el("section", { class: "card sec", id: `s${at}` }, s?.title ? el("h2", { tabindex: "-1" }, s.title) : null,
      el("p", { class: "d" }, "No pude mostrar esta parte. Pídemela otra vez por WhatsApp."));
  }
}

function nav(sections) {
  const titled = sections.map((s, i) => [s.title, `s${i}`]).filter(([title]) => title);
  if (titled.length < NAV_FROM) return null;
  let chosen = -1;
  const chips = titled.map(([title, id], i) => el("a", { href: `#${id}`, onclick: (e) => {
    e.preventDefault();
    chosen = i;
    document.getElementById(id).scrollIntoView();
    document.querySelector(`#${id} h2`).focus({ preventScroll: true });
    mark();
  } }, title));
  const bar = el("nav", { class: "jump", "aria-label": "Secciones" }, chips);
  const mark = () => {
    if (!bar.isConnected) return removeEventListener("scroll", mark);
    const room = document.documentElement.scrollHeight - innerHeight, top = bar.getBoundingClientRect().bottom + 24;
    const line = top + (room > 0 ? scrollY / room : 0) * (innerHeight - top);
    const passed = titled.filter(([, id]) => document.getElementById(id).getBoundingClientRect().top <= line).length;
    const current = chosen >= 0 ? chosen : Math.max(0, passed - 1);
    chips.forEach((chip, i) => {
      if (chip.hasAttribute("aria-current") === (i === current)) return;
      if (i !== current) return chip.removeAttribute("aria-current");
      chip.setAttribute("aria-current", "true");
      bar.scrollTo({ left: chip.offsetLeft - 16 });
    });
  };
  const free = () => { chosen = -1; };
  addEventListener("scroll", mark, { passive: true });
  addEventListener("touchmove", free, { passive: true });
  addEventListener("wheel", free, { passive: true });
  requestAnimationFrame(mark);
  return bar;
}

export function page(d) {
  const sections = d.s || [], title = d.t || "Anton", kind = sections.find((s) => TYPES.includes(s.type))?.type || "text";
  document.title = title;
  show(head(title, d.g, icon(kind)), d.i ? el("p", { class: "lead" }, rich(d.i)) : null, nav(sections), sections.map(safe));
}
