import { count, el, message as announce } from "./ui.js?v=11";

const [app, dock, sheet, toastBox] = ["app", "tabs", "sheet", "toast"].map((id) => document.getElementById(id));
const MONTHS = ["enero", "febrero", "marzo", "abril", "mayo", "junio", "julio", "agosto", "septiembre", "octubre", "noviembre", "diciembre"];
const WEEKDAYS = ["dom", "lun", "mar", "mié", "jue", "vie", "sáb"];
const TABS = { summary: "Resumen", moves: "Movimientos", settings: "Ajustes" };
const ICONS = { Supermercado: "🛒", "Comida fuera": "🍽️", "Café y snacks": "☕", Transporte: "🚕", Universidad: "🎓", Suscripciones: "🔁",
  Salud: "💊", Ocio: "🎬", Compras: "🛍️", Casa: "🏠", "Celular e internet": "📱", Transferencias: "🤝", Ahorro: "🐖", Efectivo: "💵", Otros: "🧾" };
const KIND_ICONS = { cash: "🏧", in: "💸", own: "🔄", saving: "🐖", card: "💳", refund: "↩️" };
const KIND_NAMES = { cash: "Cajero", in: "Transferencia recibida", own: "Entre tus cuentas", saving: "Ahorro", card: "Pago de tarjeta", refund: "Reverso" };
const FLOWS = { all: "Todo", out: "Gastos", in: "Entradas" };
const PATHS = {
  summary: "M4 11.4 12 5l8 6.4V19a1 1 0 0 1-1 1h-4.5v-5h-5v5H5a1 1 0 0 1-1-1z",
  moves: "M5 7h14M5 12h14M5 17h8",
  settings: "M4 8h8M18 8h2M4 16h2M12 16h8M18 8a3 3 0 1 1-6 0 3 3 0 0 1 6 0zM12 16a3 3 0 1 1-6 0 3 3 0 0 1 6 0z",
  next: "m9 6 6 6-6 6", up: "M12 19V5M6 11l6-6 6 6", down: "M12 5v14M6 13l6 6 6-6", back: "m15 6-6 6 6 6", check: "m5 12.5 4.5 4.5L19 7.5", copy: "M9 9h10v10H9zM5 15V5h10", close: "M6 6l12 12M18 6 6 18",
};
const view = { tab: "summary", month: 2, category: null, when: null, flow: "all", search: "", limit: 40, editing: false, drawn: false, skipped: new Set() };
const NO_FILTER = { category: null, when: null, flow: "all", search: "" };
const sheets = [];
let data;

function svg(tag, attributes = {}, ...children) {
  const node = document.createElementNS("http://www.w3.org/2000/svg", tag);
  for (const [name, value] of Object.entries(attributes)) node.setAttribute(name, value);
  node.append(...children.filter(Boolean));
  return node;
}

const icon = (name) => svg("svg", { class: "i", viewBox: "0 0 24 24", "aria-hidden": "true" }, svg("path", { d: PATHS[name] }));
const button = (label, onclick, kind = "btn-quiet", ...more) => el("button", { class: `btn ${kind}`, type: "button", onclick }, more, label);
const rich = (text) => text.split("*").map((part, index) => (index % 2 ? el("b", {}, part) : part));
const calm = () => matchMedia("(prefers-reduced-motion: reduce)").matches;

const dates = new Map();
let clock;
function dateOf(iso) {
  if (!dates.has(iso)) {
    clock ||= new Intl.DateTimeFormat("en-CA", { timeZone: data.zone, year: "numeric", month: "numeric", day: "numeric", hour: "2-digit", minute: "2-digit", hourCycle: "h23" });
    const parts = Object.fromEntries(clock.formatToParts(new Date(iso)).map(({ type, value }) => [type, value]));
    const [year, month, day] = [parts.year, parts.month, parts.day].map(Number);
    dates.set(iso, { year, month, day, clock: `${parts.hour}:${parts.minute}`, number: Date.UTC(year, month - 1, day) / 864e5, weekday: new Date(Date.UTC(year, month - 1, day)).getUTCDay() });
  }
  return dates.get(iso);
}
const monthName = (iso) => MONTHS[dateOf(iso).month - 1];
const date = (iso) => `${dateOf(iso).day} ${monthName(iso).slice(0, 3)}`;
const weekday = (iso) => `${WEEKDAYS[dateOf(iso).weekday]} ${date(iso)}`;
const daysBetween = (from, to) => Math.max(1, dateOf(to).number - dateOf(from).number);
const sameMonth = (a, b) => dateOf(a).year === dateOf(b).year && dateOf(a).month === dateOf(b).month;
const capital = (text) => text[0].toUpperCase() + text.slice(1);
const relativeDay = (iso) => ["Hoy", "Ayer"][dateOf(data.now).number - dateOf(iso).number] || capital(weekday(iso));
const list = (items) => (items.length < 2 ? items.join("") : `${items.slice(0, -1).join(", ")} y ${items.at(-1)}`);

function money(value, digits = Number.isInteger(Math.round(Math.abs(value) * 100) / 100) ? 0 : 2) {
  return `${value < -0.004 ? "−" : ""}$${Math.abs(value).toLocaleString("en-US", { minimumFractionDigits: digits, maximumFractionDigits: digits })}`;
}
const whole = (value) => money(Math.round(value), 0);
const about = (value) => `~${whole(value)}`;
const toneOf = (move) => (move.through !== null ? "aside" : move.canceled ? "off" : move.in ? "in" : "");
const costOf = (move) => (move.spend ? move.share ?? move.amount : 0);
const total = (moves) => moves.reduce((sum, move) => sum + costOf(move), 0);

async function api(name, body = {}) {
  const response = await fetch(`api/finance/${name}`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
  const answer = await response.json().catch(() => ({}));
  if (!response.ok) throw Object.assign(new Error(answer.error || "Sin conexión"), { status: response.status });
  return answer;
}

function toast(text, undo, failed) {
  toastBox.replaceChildren(el("span", {}, text), undo ? el("button", { type: "button", onclick: () => { toastBox.classList.remove("on"); undo(); } }, "Deshacer") : "");
  (sheet.open ? sheet : document.body).append(toastBox);
  requestAnimationFrame(() => toastBox.classList.add("on"));
  clearTimeout(toastBox.timer);
  toastBox.timer = setTimeout(() => toastBox.classList.remove("on"), Math.max(undo ? 7000 : 4000, 1800 + 55 * text.length) * (failed ? 1.5 : 1));
}

async function change(name, body) {
  try {
    data = await api(name, body);
    render();
    return data;
  } catch (error) {
    if (error.status === 403) { closeSheet(); return expired("page", null); }
    toast("El cambio no se guardó. Revisa tu conexión e inténtalo otra vez.", null, true);
    return null;
  }
}

const nameOf = (node) => node.getAttribute("aria-label") || node.textContent;

function focusOn(root, label) {
  [...root.querySelectorAll("button, input, a")].find((node) => nameOf(node) === label)?.focus({ preventScroll: true });
}

function openSheet(build) {
  if (!sheets.length) sheet.opener = document.activeElement === document.body ? null : nameOf(document.activeElement);
  sheets.push(build);
  view.picking = view.naming = null;
  history.pushState({ depth: sheets.length }, "");
  fillSheet();
  if (sheet.open) return;
  sheet.showModal();
  requestAnimationFrame(() => sheet.classList.add("on"));
}

function fillSheet(focus) {
  const { title, body } = sheets.at(-1)(), heading = el("h2", { tabindex: "-1" }, title);
  sheet.replaceChildren(...[el("header", {}, sheets.length > 1 ? el("button", { class: "round", type: "button", "aria-label": "Volver", onclick: () => history.back() }, icon("back")) : null, heading,
    el("button", { class: "round", type: "button", "aria-label": "Cerrar", onclick: closeSheet }, icon("close"))), el("div", { class: "body" }, body), toastBox.parentNode === sheet ? toastBox : null].filter(Boolean));
  if (sheet.open || !focus) requestAnimationFrame(() => (focus ? focusOn(sheet, focus) : heading.focus({ preventScroll: true })));
}

function hideSheet() {
  sheets.length = 0;
  sheet.classList.remove("on");
  setTimeout(() => {
    if (sheets.length || !sheet.open) return;
    sheet.close();
    document.body.append(toastBox);
    if (sheet.opener && (document.activeElement === document.body || !document.activeElement)) focusOn(app, sheet.opener);
  }, calm() ? 0 : 200);
}

function closeSheet() {
  if (sheets.length) history.go(-sheets.length);
}

addEventListener("popstate", () => {
  const depth = history.state?.depth || 0;
  if (!sheets.length) return;
  if (!depth) return hideSheet();
  sheets.length = Math.min(depth, sheets.length);
  view.picking = view.naming = null;
  fillSheet();
});
sheet.addEventListener("cancel", (event) => { event.preventDefault(); history.back(); });
sheet.addEventListener("click", (event) => { if (event.target === sheet) closeSheet(); });

function card(title, side, ...children) {
  return el("section", { class: "card" }, title ? el("div", { class: "title" }, el("h2", {}, title), side || null) : null, children);
}

function pick(options, chosen, choose, label) {
  return el("div", { class: "pick", role: "group", "aria-label": label }, options.map(([value, name]) => el("button", {
    type: "button", "aria-label": `${label}: ${name}`, "aria-pressed": String(value === chosen), onclick: () => { choose(value); render(); } }, name)));
}

function face(item) {
  if (!item.person) return el("span", { class: "face", "aria-hidden": "true" }, KIND_ICONS[item.kind] || ICONS[item.category] || "🧾");
  const words = item.name.split(" "), shade = [...item.label].reduce((sum, letter) => sum + letter.codePointAt(0), 0) % 5;
  return el("span", { class: `face who${shade}`, "aria-hidden": "true" }, words.slice(0, 2).map((word) => word[0]).join("").toUpperCase());
}

function row({ lead, title, detail, amount, tone = "", onclick, label, more = !amount }) {
  return el(onclick ? "button" : "div", { class: "row", ...(onclick ? { type: "button", onclick, "aria-label": label } : {}) }, lead,
    el("span", { class: "x" }, el("span", { class: "name" }, title), detail ? el("small", {}, detail) : null),
    amount ? el("span", { class: `n ${tone}` }, amount) : null, onclick && more ? icon("next") : null);
}

function grouped(moves) {
  const groups = new Map();
  for (const move of moves) groups.set(move.label, [...(groups.get(move.label) || []), move]);
  return [...groups.values()].map((group) => ({ ...group[0], moves: group, total: total(group) })).sort((a, b) => b.total - a.total);
}

const spentIn = (category, monthAt) => data.moves.filter((move) => move.spend && move.category === category && sameMonth(move.at, monthAt));

function monthBars(amounts) {
  const top = Math.max(1, ...amounts);
  return el("div", { class: "months" }, data.months.map((month, index) => el("div", { class: index === data.months.length - 1 ? "now" : "" },
    el("span", {}, monthName(month.at)), el("i", { vars: { size: `${Math.max(1, (amounts[index] / top) * 100)}%` } }), el("b", {}, whole(amounts[index])))));
}

function monthChart() {
  const { line, before } = data.month, length = Math.max(31, before.length), [width, height, floor] = [326, 150, 146];
  const top = Math.max(1, ...line, ...before) * 1.06, x = (day) => (day / length) * width, y = (amount) => floor - (amount / top) * (floor - 8);
  const trace = (amounts) => `M0 ${floor}${amounts.map((amount, index) => `L${x(index + 1).toFixed(1)} ${y(amount).toFixed(1)}`).join("")}`;
  const today = line.length, main = svg("path", { class: "line", d: trace(line), pathLength: 1 });
  const rule = svg("path", { class: "rule" }), dot = svg("circle", { class: "dot", r: 5 }), ghost = svg("circle", { class: "ghost", r: 4 });
  const reading = el("p", { class: "reading" });
  const show = (day) => {
    const now = line[Math.min(day, today) - 1], then = before[Math.min(day, before.length) - 1];
    const at = Math.min(day, today);
    scrub.value = day;
    rule.setAttribute("d", `M${x(day)} 4V${floor}`);
    dot.setAttribute("cx", x(at)); dot.setAttribute("cy", y(now ?? 0));
    ghost.setAttribute("cx", x(day)); ghost.setAttribute("cy", y(then ?? 0));
    ghost.setAttribute("opacity", then === undefined ? 0 : 1);
    const parts = [day <= today ? el("span", { class: "key" }, el("i", {}), `${whole(now ?? 0)} al ${day} de ${monthName(data.month.at)}`) : null,
      then === undefined ? null : el("span", { class: "key old" }, el("i", {}), `${whole(then)} al ${day} de ${monthName(data.month.before_at)}`)];
    reading.replaceChildren(...parts.filter(Boolean));
    scrub.setAttribute("aria-valuetext", parts.filter(Boolean).map((part) => part.textContent).join(", "));
  };
  const scrub = el("input", { type: "range", min: 1, max: length, value: today, "aria-label": "Día del mes", oninput: () => show(Number(scrub.value)), onpointerup: () => show(today), onpointercancel: () => show(today), onblur: () => show(today) });
  show(today);
  const plot = svg("svg", { viewBox: `0 0 ${width} ${height}`, "aria-hidden": "true" }, svg("path", { class: "floor", d: `M0 ${floor}H${width}` }),
    before.length ? svg("path", { class: "old", d: trace(before) }) : null, svg("path", { class: "area", d: `${trace(line)}V${floor}Z` }), rule, main, ghost, dot);
  if (!view.drawn && !calm()) main.animate([{ strokeDasharray: 1, strokeDashoffset: 1 }, { strokeDasharray: 1, strokeDashoffset: 0 }], { duration: 700, easing: "cubic-bezier(0.23, 1, 0.32, 1)" });
  view.drawn = true;
  return [el("div", { class: "plot" }, plot, scrub), reading];
}

function monthHero() {
  const { spent, same_days: before, received, at, before_at: beforeAt, closed } = data.month, extra = Math.round(spent) - Math.round(before ?? 0);
  const then = `${monthName(beforeAt)}${closed ? "" : " a esta fecha"}`;
  const close = before && Math.abs(extra) < Math.max(3, before * 0.05);
  const verdict = !before ? null : close ? ["", `Casi lo mismo que en ${then}`]
    : [extra > 0 ? "more" : "less", `${whole(Math.abs(extra))} ${extra > 0 ? "más" : "menos"} que en ${then}`];
  const rest = received - spent;
  return el("section", { class: "month" }, el("h1", {}, `En ${monthName(at)} ${closed ? "gastaste" : "llevas gastados"}`), el("p", { class: "hero" }, whole(spent)),
    verdict ? el("p", { class: `verdict ${verdict[0]}` }, close ? null : icon(extra > 0 ? "up" : "down"), verdict[1]) : null, monthChart(),
    received ? el("p", { class: "muted" }, `Te entraron ${whole(received)}: ${Math.abs(rest) < 1 ? "lo mismo que gastaste" : `${whole(Math.abs(rest))} ${rest > 0 ? "más" : "menos"} de lo que gastaste`}.`) : null);
}

function noticed() {
  const lead = { through: "↪️", person: "🤝", weekday: "📅", sender: "💸", cash: "💵", missed: "✉️" }, latest = data.months.findIndex((month) => sameMonth(month.at, data.month.at));
  const open = { through: (item) => labelSheet(item.label), person: (item) => labelSheet(item.label), sender: (item) => labelSheet(item.label), habit: (item) => labelSheet(item.label), category: (item) => categorySheet(item.category, latest), cash: () => cashSheet };
  const items = data.noticed.slice(0, 4);
  if (data.missed) items.push({ kind: "missed", text: `No entendí ${count(data.missed, "aviso", "avisos")} de tu banco: *${data.missed === 1 ? "ese movimiento falta" : "esos movimientos faltan"}* en estas cuentas.` });
  if (!items.length) return null;
  return el("section", { class: "noticed" }, el("h2", {}, "Lo que noté"), items.map((item) => {
    const build = open[item.kind]?.(item), act = item.kind === "missed" ? () => go("settings") : build && (() => openSheet(build));
    return el(act ? "button" : "div", { class: "note", ...(act ? { type: "button", onclick: act } : {}) },
      el("span", { class: "face", "aria-hidden": "true" }, lead[item.kind] || ICONS[item.category] || "🧾"), el("span", { class: "x" }, rich(item.text)), act ? icon("next") : null);
  }));
}

function unsorted() {
  const waiting = data.unsorted.filter((each) => !view.skipped.has(each.label)), [item] = waiting;
  if (!item) return null;
  const other = "Otra cosa";
  const asking = card("¿En qué fue?", el("span", { class: "muted" }, `${waiting.length} por ordenar`),
    row({ lead: face(item), title: item.name, detail: `${count(item.times, "vez", "veces")} en 30 días`, amount: money(item.total, 2), more: true, onclick: () => openSheet(labelSheet(item.label)) }),
    el("div", { class: "chips", role: "group", "aria-label": `Categoría de ${item.name}` }, [...data.choices, other].map((name) => el("button", { type: "button", onclick: () => recategorize(item, name === other ? item.category : name) }, name))),
    button("Saltar", () => { view.skipped.add(item.label); render(); }, "btn-quiet block"));
  asking.id = "unsorted";
  return asking;
}

function owed() {
  const open = data.splits.filter((split) => split.missing > 0 && dateOf(data.now).number - dateOf(split.at).number <= 30);
  if (!open.length) return null;
  return card("Te deben", el("span", { class: "muted" }, money(open.reduce((sum, split) => sum + split.share * split.missing, 0))), open.map((split) => row({ title: split.label, more: true,
    detail: `${date(split.at)} · ${split.missing === 1 ? "falta 1 persona" : `faltan ${split.missing} personas`}`, amount: money(split.share * split.missing, 2), onclick: () => openSheet(splitSheet(split)) })));
}

function categories() {
  const month = data.months[view.month], current = sameMonth(month.at, data.month.at), usual = current ? data.same_days : {};
  const top = Math.max(1, ...month.categories.map(([, amount]) => amount), ...Object.values(usual));
  const sum = month.categories.reduce((all, [, amount]) => all + amount, 0);
  const hasMark = month.categories.some(([category]) => usual[category]);
  return card("En qué se va", data.months.length < 2 ? null : pick(data.months.map((each, index) => [index, monthName(each.at).slice(0, 3)]), view.month, (value) => { view.month = value; }, "Mes"),
    current && sum ? null : el("p", { class: "muted" }, sum ? `${whole(sum)} en ${monthName(month.at)}` : `Sin gastos en ${monthName(month.at)}.`),
    month.categories.map(([category, amount]) => {
      const names = grouped(spentIn(category, month.at)).map((group) => group.name);
      const who = category === "Efectivo" ? "Estimado por tus retiros" : list([...names.slice(0, 2), ...(names.length > 2 ? [`${names.length - 2} más`] : [])]);
      return el("button", { type: "button", class: `category${category === "Efectivo" ? " cash" : ""}`, onclick: () => openSheet(category === "Efectivo" ? cashSheet : categorySheet(category, view.month)) },
        el("span", { class: "face", "aria-hidden": "true" }, ICONS[category] || "🧾"), el("span", { class: "x" }, el("span", { class: "name" }, category), el("small", {}, who)), el("span", { class: "n" }, whole(amount)),
        el("span", { class: "meter" }, el("i", { vars: { size: `${(amount / top) * 100}%` } }), usual[category] ? el("u", { vars: { size: `${(usual[category] / top) * 100}%` } }) : null));
    }),
    hasMark ? el("p", { class: "legend" }, el("u", {}), data.month.closed ? `Lo que gastaste en ${monthName(data.month.before_at)}` : `Lo que llevabas en ${monthName(data.month.before_at)} a esta fecha`) : null);
}

function weeks() {
  const days = data.days, amounts = days.map((day) => day.bank + day.cash).sort((a, b) => b - a), top = Math.max(1, amounts[2] ?? amounts[0]), winner = data.noticed.find((item) => item.kind === "weekday")?.day;
  if (days.length < 8) return null;
  const rows = [];
  for (let first = 0; first < days.length; first += 7) rows.push(days.slice(first, first + 7));
  return card("Tus últimas semanas", null, el("div", { class: "weeks" },
    el("div", { class: "week names", "aria-hidden": "true" }, el("span", {}), [..."LMMJVSD"].map((letter, index) => el("span", { class: index === winner ? "win" : "" }, letter)), el("span", {}, "Total")),
    rows.map((week) => el("div", { class: "week" }, el("small", {}, date(week[0].at)), Array.from({ length: 7 }, (_, index) => {
      const day = week[index];
      if (!day) return el("span", {});
      const spent = day.bank + day.cash;
      return el("button", { type: "button", "aria-label": `${weekday(day.at)}: ${whole(spent)}`, class: spent < 0.5 ? "none" : winner === undefined || index === winner ? "win" : "", onclick: () => openSheet(daySheet(day)) },
        el("i", { vars: { size: spent < 0.5 ? "5px" : `${7 + 21 * Math.sqrt(Math.min(1, spent / top))}px` } }));
    }), el("b", {}, whole(week.reduce((sum, day) => sum + day.bank + day.cash, 0)))))),
  el("p", { class: "muted" }, "Un punto más grande es un día de más gasto."));
}

function amountOf(text) {
  const digits = text.replace(/[^\d.,-]/g, "").replace(/([.,])(\d{1,2})$/, "_$2").replace(/[.,]/g, "").replace("_", ".");
  return /^\d+(\.\d+)?$/.test(digits) ? Number(digits) : NaN;
}

function balanceForm() {
  const field = (id, placeholder) => el("input", { type: "text", inputmode: "decimal", placeholder, id, autocomplete: "off" });
  const input = field("balance", "240.50"), pocket = field("cash", "10");
  const save = () => {
    const amount = amountOf(input.value), cash = pocket.value.trim() ? amountOf(pocket.value) : undefined;
    const wrong = Number.isNaN(amount) ? input : Number.isNaN(cash) ? pocket : null;
    if (wrong) { toast("Escribe el monto en números, por ejemplo 240.50.", null, true); return wrong.focus(); }
    view.editing = false;
    return change("balance", { amount, cash }).then((saved) => {
      if (!saved) return;
      toast(`Saldo guardado: ${money(amount)}${cash === undefined ? "" : ` y ${money(cash)} en efectivo`}`);
      app.querySelector(".says")?.closest(".card").scrollIntoView({ block: "center", behavior: calm() ? "auto" : "smooth" });
      focusOn(app, "Corregir saldo");
    });
  };
  for (const each of [input, pocket]) each.addEventListener("keydown", (event) => { if (event.key === "Enter") save(); });
  return [el("div", { class: "pair" }, el("div", {}, el("label", { class: "muted", for: "balance" }, "En el banco"), input), el("div", {}, el("label", { class: "muted", for: "cash" }, "En efectivo, si tienes"), pocket)),
    button("Guardar saldo", save, "btn-accent block")];
}

function confirming() {
  const [item] = data.held, other = "Otra cosa";
  if (!item) return null;
  const why = { name: "Tu banco no dice en qué fue.", size: "Es mucho más de lo que sueles pagar.", amount: `Puede ser ${money(item.amount)} o ${money(item.other ?? 0)}.` }[item.doubt];
  const answers = item.doubt === "name" ? [...data.choices, other].map((name) => [name, { category: name === other ? "Otros" : name }])
    : item.doubt === "amount" ? [item.amount, item.other].map((amount) => [money(amount), { amount }]) : [["Contar movimiento", {}]];
  return card("Por confirmar", el("span", { class: "muted" }, count(data.held.length, "movimiento", "movimientos")),
    row({ lead: face(item), title: item.name, detail: relativeDay(item.at), amount: money(item.amount, 2) }), el("p", { class: "muted" }, `${why} No lo cuento hasta que me digas.`),
    el("div", { class: "chips", role: "group", "aria-label": `Confirmar ${item.name}` }, answers.map(([name, answer]) => el("button", { type: "button", onclick: () => confirmMove(item, answer) }, name))),
    button("Borrar movimiento", () => removeMove(item), "btn-quiet block"));
}

async function confirmMove(item, answer) {
  const saved = await change("confirm", { id: item.id, ...answer });
  if (saved) toast(`${item.name}, ${money(answer.amount ?? item.amount, 2)}, ya cuenta`);
}

async function removeMove(item) {
  if (sheets.length) closeSheet();
  const saved = await change("dismiss", { id: item.id });
  if (saved) toast(`${item.name}, ${money(item.amount, 2)}, borrado`, () => change("reinstate", { id: item.id }));
}

async function restoreMove(item) {
  const saved = await change("reinstate", { id: item.id });
  if (saved) toast(`${item.name}, ${money(item.amount, 2)}, está de vuelta`);
}

async function showForecast(show) {
  const saved = await change("forecast", { show });
  if (saved) toast(show ? "Pronóstico a la vista" : "Pronóstico oculto", () => change("forecast", { show: !show }));
}

function forecast() {
  const f = data.forecast, short = f.leftover !== null && f.leftover < 0;
  const fix = data.stated ? el("div", { class: "asking" }, button("Corregir saldo", () => { view.editing = true; render(); document.getElementById("balance").focus(); })) : null;
  if ((f.leftover === null || data.hides_forecast) && data.balance !== null) {
    return card(null, null, el("p", { class: "says" }, "Tienes ", el("b", {}, money(data.balance)), " en el banco"), data.hides_forecast ? null : el("p", { class: "muted" }, "Con 2 semanas de movimientos te digo hasta cuándo te alcanza."), view.editing ? balanceForm() : fix);
  }
  if (f.leftover === null || data.hides_forecast) {
    return card(data.hides_forecast ? "¿Cuánto tienes?" : "¿Te alcanza hasta fin de mes?", null, el("p", { class: "muted" }, "Escribe tu saldo una vez y lo actualizo con cada movimiento. Los avisos de tu banco no lo traen."), balanceForm());
  }
  const last = new Date(new Date(f.until).getTime() - 864e5).toISOString(), perDay = whole(Math.max(0, Math.floor(f.free / f.days)));
  const verdict = short && f.free <= 0 ? (!f.from_balance ? ["Gastaste de más desde tu último ", f.payday, ": "] : data.bills.length ? ["Te faltan para tus pagos fijos: "] : f.free < -0.5 ? ["Te pasaste de tu saldo por "] : ["Ya no te queda plata"]).concat(f.free < -0.5 ? el("b", {}, about(-f.free)) : [])
    : short ? ["Te alcanza hasta el ", el("b", {}, `${dateOf(f.runs_out).day} de ${monthName(f.runs_out)}`)]
      : f.payday ? [f.from_balance ? `Llegas al ${f.payday} del ${date(f.until)} con ` : `De este ${f.payday} te sobrarán `, el("b", {}, about(f.leftover))]
        : [`Terminas ${monthName(last)} con `, el("b", {}, about(f.leftover))];
  const covered = short ? (f.free <= 0 ? 0 : Math.min(0.97, daysBetween(data.now, f.runs_out) / f.days)) : 1;
  const detail = short && f.free > 0 ? `${f.payday ? `Es ${count(daysBetween(f.runs_out, f.until), "día", "días")} antes del ${f.payday}.` : "Eso, si no te entra más plata."} Para llegar${f.payday ? "" : " a fin de mes"}, gasta hasta ${perDay} al día.`
    : `${f.payday || short ? "" : "Eso, si no te entra más plata. "}Gastas unos ${whole(f.everyday)} al día, sin contar pagos fijos${f.one_offs ? " ni compras grandes" : ""}.`;
  const figures = [data.balance !== null ? ["Banco", money(data.balance)] : null, data.wallet ? ["Billetera", about(data.wallet)] : null].filter(Boolean);
  return card(null, null, el("p", { class: `says${short ? " bad" : ""}` }, verdict), el("div", { class: `gauge${short ? " bad" : ""}`, "aria-hidden": "true" }, el("i", { vars: { size: `${covered * 100}%` } })),
    el("p", { class: "muted" }, detail), figures.length ? el("dl", { class: "figures" }, figures.map(([name, value]) => el("div", {}, el("dt", {}, name), el("dd", {}, value)))) : null,
    view.editing || data.balance === null ? balanceForm() : fix);
}

function upcoming() {
  if (!data.bills.length) return null;
  return card(data.forecast.payday ? `Antes del ${data.forecast.payday}` : "Próximos pagos", el("span", { class: "muted" }, money(data.bills.reduce((sum, bill) => sum + bill.amount, 0))),
    data.bills.map((bill) => row({ title: bill.label, detail: capital(weekday(bill.at)), amount: money(bill.amount, 2) })));
}

function summary() {
  if (!data.moves.length) return [confirming(), empty()];
  const known = data.forecast.leftover !== null || data.balance !== null;
  return [monthHero(), confirming(), known ? forecast() : null, noticed(), unsorted(), owed(), categories(), known ? null : forecast(), upcoming(), weeks()];
}

function empty() {
  return el("section", { class: "empty" }, el("div", { "aria-hidden": "true" }, [0, 1].map(() => el("i", {}))), el("h2", {}, "Todavía no hay movimientos"),
    el("p", { class: "muted" }, "Aquí verás tus compras, retiros y transferencias apenas llegue un aviso de tu banco."));
}

function describe(move) {
  if (move.through !== null) return move.in ? `No es tuya${move.through ? `: va para ${move.through}` : ""}` : move.through ? `De ${move.through}: no cuenta` : "No cuenta como tuyo";
  if (move.canceled) return "Anulado: no cuenta";
  if (move.settles) return move.settles;
  if (move.share) return `Entre ${move.people}, tu parte ${money(move.share, 2)}`;
  if (move.kind !== "spend") return KIND_NAMES[move.kind];
  return move.fixed ? `${move.category} · pago fijo` : move.category;
}

function moveRow(move, detail = describe(move)) {
  const amount = `${move.in ? "+" : ""}${money(move.amount, 2)}`;
  return row({ lead: face(move), title: move.name, detail, amount, tone: toneOf(move), onclick: () => openSheet(labelSheet(move.label, move.id)), label: `${move.name}, ${amount}, ${relativeDay(move.at)}` });
}

function moveList() {
  const wanted = view.search.normalize("NFD").replace(/\p{M}/gu, "").toLowerCase().trim();
  const plain = wanted.replace(/^\$/, ""), text = (move) => `${move.label} ${move.name} ${move.category} ${money(move.amount, 2)} ${move.amount.toFixed(2)}`.normalize("NFD").replace(/\p{M}/gu, "").toLowerCase();
  const all = data.moves.filter((move) => (view.when === null || sameMonth(move.at, data.months[view.when].at)) && (!view.category || (move.category === view.category && move.spend)) && (view.flow === "all" || (view.flow === "in" ? move.in : !move.in))
    && (!plain || text(move).includes(plain)));
  const days = Object.entries(Object.groupBy ? Object.groupBy(all.slice(0, view.limit), (move) => dateOf(move.at).number) : all.slice(0, view.limit).reduce((groups, move) => ({ ...groups, [dateOf(move.at).number]: [...(groups[dateOf(move.at).number] || []), move] }), {})).sort(([a], [b]) => b - a);
  if (!all.length) return data.moves.length ? [el("p", { class: "muted none" }, view.search ? `Nada coincide con «${view.search}».` : "No hay movimientos con este filtro.")] : [empty()];
  return [...days.map(([, moves]) => el("section", { class: "day" }, el("h2", {}, relativeDay(moves[0].at), total(moves) ? el("span", {}, money(total(moves), 2)) : null), moves.map((move) => moveRow(move)))),
    all.length > view.limit ? button(`Ver ${count(Math.min(60, all.length - view.limit), "movimiento", "movimientos")} más`, () => { view.limit += 60; render(); }, "btn-quiet block") : null].filter(Boolean);
}

function moves() {
  const found = el("div", { class: "days" }, moveList());
  const search = el("input", { type: "search", placeholder: "Buscar por nombre o monto", "aria-label": "Buscar movimientos", value: view.search, autocomplete: "off",
    oninput: () => { view.search = search.value; view.limit = 40; found.replaceChildren(...moveList()); } });
  return [el("div", { class: "filters" }, search, el("div", { class: "chips" }, Object.entries(FLOWS).map(([flow, name]) => el("button", { type: "button", "aria-pressed": String(view.flow === flow),
    onclick: () => { view.flow = flow; view.limit = 40; render(); } }, name)), view.category ? el("button", { type: "button", class: "drop", "aria-pressed": "true", "aria-label": `Quitar filtro ${view.category}`,
    onclick: () => { Object.assign(view, { category: null, when: null }); render(); } }, view.when === null ? view.category : `${view.category} en ${monthName(data.months[view.when].at)}`, icon("close")) : null)), found];
}

function categorySheet(category, index) {
  return () => {
    const month = data.months[index], amounts = data.months.map((each) => each.categories.find(([name]) => name === category)?.[1] || 0);
    const groups = grouped(spentIn(category, month.at)), usual = sameMonth(month.at, data.month.at) ? data.same_days[category] : undefined;
    return { title: category, body: [el("p", { class: "hero" }, whole(amounts[index])), el("p", { class: "muted" }, `En ${monthName(month.at)}${usual === undefined ? "" : data.month.closed ? `. En ${monthName(data.month.before_at)}, ${whole(usual)}` : `. En ${monthName(data.month.before_at)} a esta fecha llevabas ${whole(usual)}`}.`),
      data.months.length > 1 ? monthBars(amounts) : null, groups.length ? [el("h3", {}, category === "Transferencias" ? "A quién" : "Dónde"), groups.slice(0, 12).map((group) => row({ lead: face(group), title: group.name,
        detail: count(group.moves.length, "vez", "veces"), amount: money(group.total, 2), onclick: () => openSheet(labelSheet(group.label)) }))] : null,
      button("Ver movimientos", () => { Object.assign(view, NO_FILTER, { category, when: index }); closeSheet(); go("moves"); }, "btn-quiet block")] };
  };
}

function labelSheet(label, moveId) {
  return () => {
    const all = data.moves.filter((move) => move.label === label), move = all.find((each) => each.id === moveId), first = move || all[0];
    if (!first) return { title: label, body: el("p", { class: "muted" }, "Sin movimientos recientes.") };
    const recent = all.filter((each) => dateOf(data.now).number - dateOf(each.at).number <= 30), sent = total(recent), got = recent.filter((each) => each.in && !each.canceled).reduce((sum, each) => sum + each.amount, 0);
    const passing = data.passing.find((each) => each.label === label), income = all.some((each) => each.kind === "in" && !each.canceled);
    const spends = all.some((each) => each.spend), editable = all.some((each) => each.kind === "spend" && !each.canceled), rest = all.filter((each) => each !== move);
    return { title: first.name, body: [
      move ? [el("p", { class: `hero${move.in ? " in" : ""}` }, `${move.in ? "+" : ""}${money(move.amount, 2)}`), el("p", { class: "muted" }, `${relativeDay(move.at)}, ${dateOf(move.at).clock} · ${describe(move)}`)]
        : passing ? [el("p", { class: "hero" }, money(passing.amount)), el("p", { class: "muted" }, passing.to ? `Lo que te llega se lo pasas a ${passing.to}. No lo cuento como tuyo.` : "No lo cuento como tuyo.")]
        : [el("p", { class: "hero" }, whole(sent || got)), el("p", { class: "muted" }, sent && got ? `Le pasaste en los últimos 30 días. Te mandó ${whole(got)}.` : `${got ? "Te mandó" : first.person ? "Le pasaste" : "Gastaste"} en los últimos 30 días.`)],
      spends && all.length > 1 && data.months.length > 1 ? [el("h3", {}, "Por mes"), monthBars(data.months.map((month) => total(all.filter((each) => sameMonth(each.at, month.at)))))] : null,
      editable ? categoryPicker(first, all.length) : null,
      first.person || passing ? namePicker(first) : null,
      move ? button("Borrar movimiento", () => removeMove(move), "btn-quiet block") : null,
      passing || income ? button(passing ? "Sí es mía" : "No es mía", () => setMine(first, Boolean(passing)), "btn-quiet block") : null,
      rest.length ? [el("h3", {}, move ? "Otros movimientos" : "Movimientos"), rest.slice(0, 10).map((each) => row({ title: capital(weekday(each.at)), detail: describe(each), amount: `${each.in ? "+" : ""}${money(each.amount, 2)}`, tone: toneOf(each) })),
        rest.length > 10 ? button(`Ver los ${all.length} movimientos`, () => { Object.assign(view, NO_FILTER, { search: first.name }); closeSheet(); go("moves"); }, "btn-quiet block") : null] : null] };
  };
}

function categoryPicker(item, count) {
  if (view.picking !== item.label) {
    return el("div", { class: "row choose" }, el("span", { class: "x" }, el("span", { class: "name" }, item.category), el("small", {}, "Categoría")), button("Cambiar", () => { view.picking = item.label; fillSheet(item.category); }));
  }
  return [el("h3", {}, count > 1 ? `Categoría para todo lo de ${item.name}` : "Categoría"), el("div", { class: "chips" }, data.categories.map((category) => el("button", { type: "button", "aria-pressed": String(category === item.category),
    onclick: () => { view.picking = null; view.focus = "Cambiar"; recategorize(item, category); } }, category)))];
}

function namePicker(item) {
  if (view.naming !== item.label) {
    return el("div", { class: "row choose" }, el("span", { class: "x" }, el("span", { class: "name" }, item.name), el("small", {}, "Nombre")), button("Cambiar nombre", () => { view.naming = item.label; fillSheet("Nombre nuevo"); }));
  }
  const input = el("input", { type: "text", "aria-label": "Nombre nuevo", placeholder: "Mamá", maxlength: 30, autocomplete: "off" });
  const save = async () => {
    if (!input.value.trim()) return input.focus();
    view.naming = null;
    view.focus = "Cambiar nombre";
    const name = input.value.trim(), saved = await change("rename", { label: item.label, name });
    if (saved) toast(`${item.name} ahora es ${name}`, () => change("rename", { label: item.label, name: item.name }));
    return null;
  };
  input.addEventListener("keydown", (event) => { if (event.key === "Enter") save(); });
  return el("div", { class: "asking" }, input, button("Guardar nombre", save, "btn-accent"));
}

async function setMine(item, mine) {
  closeSheet();
  const saved = await change("mine", { label: item.label, mine });
  if (saved) toast(mine ? `Lo de ${item.name} cuenta como tuyo` : `Lo de ${item.name} ya no cuenta como tuyo`, () => change("mine", { label: item.label, mine: !mine }));
}

function daySheet(day) {
  return () => {
    const found = data.moves.filter((move) => dateOf(move.at).number === dateOf(day.at).number);
    return { title: relativeDay(day.at), body: [el("p", { class: "hero" }, whole(day.bank + day.cash)), el("p", { class: "muted" }, `${money(day.bank)} del banco${day.cash ? ` y ${about(day.cash)} en efectivo` : ""}.`),
      found.length ? found.map((move) => moveRow(move)) : null] };
  };
}

function cashSheet() {
  const { week, spans } = data.cash;
  return { title: "Efectivo", body: [el("p", { class: "hero" }, about(week)), el("p", { class: "muted" }, "Por semana. Cuando vuelves al cajero, cuento el retiro anterior como gastado."), el("h3", {}, "Retiros"),
    spans.map((span) => row({ title: `Retiro del ${date(span.at)}`, detail: span.over ? "Ya se te debió acabar" : span.open ? "En uso" : `Duró ${count(span.days, "día", "días")}`, amount: money(span.amount, 2) }))] };
}

function correction(title, amount, text, label, key, done) {
  return () => ({ title, body: [el("p", { class: "hero" }, amount), el("p", { class: "muted" }, text), button(label, async () => { closeSheet(); if (await change("ignore", { key })) toast(done, () => change("restore", { key })); }, "btn-quiet block")] });
}

function splitSheet(split) {
  const build = correction(split.label, money(split.amount, 2), `${list(split.paid.map((paid) => `${paid.name} te pagó ${money(paid.amount, 2)} el ${date(paid.at)}`))}. Por eso cuento solo tu parte: ${money(split.share, 2)}.`,
    "No la dividí", `split:${split.id}`, `${split.label} cuenta completo: ${money(split.amount)}`);
  if (split.missing <= 0) return build;
  const text = `Hola, te toca ${money(split.share, 2)} de ${split.label}, del ${date(split.at)}.`, key = `paid:${split.id}`;
  const charge = (event) => {
    if (!navigator.share) return;
    event.preventDefault();
    navigator.share({ text }).catch(() => {});
  };
  return () => {
    const { title, body: [amount, reason, wrong] } = build();
    return { title, body: [amount, reason, el("p", { class: "muted" }, `Te ${split.missing === 1 ? "falta 1 persona" : `faltan ${split.missing} personas`}, a ${money(split.share, 2)}${split.missing === 1 ? "" : " cada una"}.`),
      el("a", { class: "btn btn-accent block", href: `https://wa.me/?text=${encodeURIComponent(text)}`, rel: "noreferrer", onclick: charge }, "Cobrar"),
      button("Ya me pagaron", async () => { closeSheet(); if (await change("ignore", { key })) toast(`Ya no te deben nada de ${split.label}`, () => change("restore", { key })); }, "btn-quiet block"), wrong] };
  };
}

async function recategorize(move, category) {
  const saved = await change("category", { label: move.label, category });
  if (saved) toast(`${move.name} ${category === move.category ? "se queda en" : "pasó a"} ${category}`, () => change("category", { label: move.label, category: saved.before ?? null }));
}

function settings() {
  const { cash, fixed, splits, payday } = data, pay = payday?.name === "sueldo" ? "sueldo" : "depósito fijo";
  const paydays = payday && list(payday.days.map((day) => (day === 31 ? "el último día del mes" : `el ${day}`)));
  return [
    payday ? payday.stated ? card("Sueldo", null, el("p", { class: "muted" }, `El próximo es el ${date(payday.next)}. Después llega ${paydays}.`),
      el("div", { class: "asking" }, button("Borrar fecha de sueldo", () => change("payday").then((saved) => saved && toast("Fecha de sueldo borrada"))))) : card(pay === "sueldo" ? "Sueldo" : "Depósito fijo", null, row({ title: `Llega ${paydays}`, detail: `${pay === "sueldo" ? "" : `${payday.label} · `}El próximo es el ${date(payday.next)}`, amount: money(payday.amount, 2), more: true,
      onclick: () => openSheet(correction(payday.label, money(payday.amount, 2), `Llega ${paydays}. Con esto calculo si te alcanza.`, `No es mi ${pay}`, `payday:${payday.label}`, `${payday.label} ya no cuenta como ${pay}`)) })) : null,
    card("Pagos fijos", fixed.length ? el("span", { class: "muted" }, `${money(fixed.reduce((sum, item) => sum + item.amount, 0))} al mes`) : null,
      fixed.length ? fixed.map((item) => row({ title: item.label, detail: `El ${item.day} de cada mes`, amount: money(item.amount, 2), more: true,
        onclick: () => openSheet(correction(item.label, money(item.amount, 2), `Lo vi ${count(item.times, "vez", "veces")}, cerca del ${item.day} de cada mes.`, "No es un pago fijo", `fixed:${item.label}`, `${item.label} salió de pagos fijos`)) }))
        : el("p", { class: "muted" }, "Aquí verás lo que te cobran cada mes, desde el segundo mes seguido.")),
    data.forecast.leftover !== null || data.hides_forecast ? card("Pronóstico", null, el("p", { class: "muted" }, data.hides_forecast ? "No te digo hasta cuándo te alcanza la plata." : "Te digo hasta cuándo te alcanza la plata, aquí y en el grupo."),
      el("div", { class: "asking" }, button(data.hides_forecast ? "Mostrar pronóstico" : "Ocultar pronóstico", () => showForecast(data.hides_forecast)))) : null,
    data.rules.length ? card("Reglas por monto", null, data.rules.map(({ rule, text }) => el("div", { class: "row choose" }, el("span", { class: "x" }, text),
      el("button", { class: "btn btn-quiet", type: "button", "aria-label": `Borrar regla: ${text}`, onclick: () => change("unrule", { rule }).then((saved) => saved && toast("Regla borrada")) }, "Borrar")))) : null,
    data.dismissed.length ? card("Movimientos borrados", null, data.dismissed.map((move) => el("div", { class: "row choose" }, el("span", { class: "x" }, el("span", { class: "name" }, move.name), el("small", {}, `${money(move.amount, 2)} · ${date(move.at)}`)),
      el("button", { class: "btn btn-quiet", type: "button", "aria-label": `Restaurar ${move.name}, ${money(move.amount, 2)}`, onclick: () => restoreMove(move) }, "Restaurar")))) : null,
    card("Compras divididas", null, splits.length ? splits.map((split) => row({ title: split.label, detail: `Entre ${split.people} · ${split.missing > 0 ? `te falta cobrar a ${count(split.missing, "persona", "personas")}` : "ya te pagaron"}`, amount: money(split.amount, 2), more: true,
      onclick: () => openSheet(splitSheet(split)) }))
      : el("p", { class: "muted" }, "Aquí verás quién te debe, cuando alguien te transfiera su parte exacta de una compra.")),
    data.passing.length ? card("Plata que no es tuya", null, data.passing.map((each) => row({ title: each.name, detail: `${each.to ? `Va para ${each.to} · ` : ""}${count(each.times, "vez", "veces")}`, amount: money(each.amount), more: true,
      onclick: () => openSheet(labelSheet(each.label)) }))) : null,
    cash.spans.length ? card("Efectivo", null, row({ title: cash.spans.length > 2 ? `${about(cash.week)} por semana` : "Tus retiros", detail: `Último retiro: ${date(cash.spans[0].at)}`, onclick: () => openSheet(cashSheet) })) : null,
    data.unread.length ? card("Avisos que no entendí", el("span", { class: "muted" }, count(data.unread.length, "formato", "formatos")),
      el("p", { class: "muted" }, "Cópialo y envíaselo a quien programa a Anton. No lleva tus datos."), el("pre", { class: "shape" }, data.unread.map((notice) => notice.shape).join("\n\n———\n\n")),
      copyButton("Copiar formato", () => data.unread.map((notice) => notice.shape).join("\n\n———\n\n"), "Formato copiado")) : null,
    data.ignored.length ? button(`Deshacer ${count(data.ignored.length, "corrección", "correcciones")}`, () => { const undone = data.ignored.length; change("restore").then((saved) => saved && toast(`${count(undone, "corrección deshecha", "correcciones deshechas")}`)); }, "btn-quiet block") : null,
    card("Avisos de tu banco", null, el("p", { class: "muted" }, `${data.mail_at ? `Última revisión: ${relativeDay(data.mail_at).toLowerCase()}, ${dateOf(data.mail_at).clock}. ` : ""}Guardo el monto, el comercio y la fecha. Descarto el resto del correo.${data.skipped
      ? ` ${count(data.skipped, "correo con claves temporales no salió", "correos con claves temporales no salieron")} de tu Gmail.` : ""}`), el("div", { class: "asking" }, button("Borrar mis movimientos", () => openSheet(forgetSheet), "btn-quiet danger"))),
  ];
}

function forgetSheet() {
  return { title: "Borrar mis movimientos", body: [el("p", { class: "muted" }, "Borro tus movimientos y los mensajes de este grupo que guardé, y dejo de leer los avisos de tu banco. No se puede deshacer."),
    button("Borrar mis movimientos", () => api("forget").then(() => { closeSheet(); message("anton", "Movimientos borrados", "Ya no leo los avisos de tu banco."); }).catch(() => toast("Tus movimientos no se borraron. Revisa tu conexión e inténtalo otra vez.", null, true)), "danger block"),
    button("Cancelar", closeSheet, "btn-quiet block")] };
}

async function copy(text) {
  try {
    await navigator.clipboard.writeText(text);
    return true;
  } catch {
    const area = el("textarea", {}, text);
    document.body.append(area);
    area.select();
    const done = document.execCommand("copy");
    area.remove();
    return done;
  }
}

function copyButton(label, text, done, then) {
  const node = el("button", { class: "btn btn-accent copy", type: "button", onclick: async () => {
    if (!(await copy(text()))) {
      if (!node.nextSibling?.matches?.("textarea")) node.after(el("textarea", { readonly: true, "aria-label": "Texto para copiar", onfocus: (event) => event.target.select() }, text()));
      return toast("No se copió. Selecciona el texto de abajo y cópialo con Ctrl C.", null, true);
    }
    node.classList.add("done");
    setTimeout(() => node.classList.remove("done"), 2500);
    toast(done);
    return then?.();
  } }, el("span", { class: "swap", "aria-hidden": "true" }, icon("copy"), icon("check")), label);
  return node;
}

function go(tab) {
  Object.assign(view, { tab, limit: 40, editing: false });
  render();
  scrollTo(0, 0);
  if (!calm()) app.animate([{ opacity: 0, transform: "translateY(6px)" }, { opacity: 1, transform: "none" }], { duration: 220, easing: "cubic-bezier(0.23, 1, 0.32, 1)" });
}

function renderDock() {
  if (!dock.children.length) {
    dock.append(el("div", {}, el("span", { class: "ind" }), Object.entries(TABS).map(([name, label]) => el("button", { type: "button", id: `tab-${name}`,
      onclick: () => { Object.assign(view, NO_FILTER); go(name); } }, icon(name), label))));
  }
  dock.hidden = false;
  dock.firstChild.style.setProperty("--at", Object.keys(TABS).indexOf(view.tab));
  for (const name of Object.keys(TABS)) document.getElementById(`tab-${name}`).setAttribute("aria-current", name === view.tab ? "page" : "false");
}

function render() {
  const label = app.contains(document.activeElement) ? nameOf(document.activeElement) : null;
  renderDock();
  app.replaceChildren(...{ summary, moves, settings }[view.tab]().filter(Boolean));
  if (label) focusOn(app, label);
  if (sheets.length) fillSheet(view.focus);
  view.focus = null;
}

function message(mood, title, text, action) {
  dock.hidden = true;
  announce(mood, title, text, action);
}

function expired(kind, ticket) {
  if (!ticket) return message("anton-oops", "Este enlace venció", "Escríbele «abre mis cuentas» a Anton y te manda uno nuevo.");
  const ask = button("Pedir enlace nuevo", async () => {
    ask.disabled = true;
    try {
      await api("renew", { ticket, kind });
      message("anton-happy", "Enlace enviado", "Ábrelo desde tu grupo en WhatsApp.");
    } catch (error) {
      if (error.status === 403) return message("anton-oops", "Este enlace venció", "Escríbele «abre mis cuentas» a Anton y te manda uno nuevo.");
      ask.disabled = false;
      toast("El enlace no se envió. Revisa tu conexión e inténtalo otra vez.", null, true);
    }
    return null;
  }, "btn-accent block");
  return message("anton-oops", "Este enlace venció", kind === "connect" ? "El enlace para conectar dura 24 horas." : "Cada enlace se abre en un solo dispositivo y dura 24 horas.", ask);
}

const loading = (text) => setTimeout(() => app.replaceChildren(el("section", { class: "empty" }, el("div", { "aria-hidden": "true" }, [0, 1, 2].map(() => el("i", {}))), el("p", { class: "muted", role: "status" }, text))), 300);

async function openAccounts(ticket) {
  const wait = loading("Abriendo tus cuentas…");
  try {
    data = ticket ? await api("open", { ticket }).catch((error) => { if (error.status === 403) return api("page"); throw error; }) : await api("page");
  } catch (error) {
    if (error.status === 403) return expired("page", ticket);
    return message("anton-oops", "La página no se abrió", "Revisa tu conexión e inténtalo otra vez.", button("Abrir mis cuentas", () => openAccounts(ticket), "btn-accent block"));
  } finally {
    clearTimeout(wait);
  }
  view.tab = TABS[data.tab] ? data.tab : view.tab;
  view.month = Math.max(0, data.months.findIndex((month) => sameMonth(month.at, data.month.at)));
  render();
  if (data.tab === "unsorted") document.getElementById("unsorted")?.scrollIntoView({ block: "center" });
}

const mock = (kind, ...children) => el("div", { class: `mock ${kind}`, "aria-hidden": "true" }, children);
const here = (text) => el("span", { class: "here" }, text);

async function connectMail(ticket) {
  document.title = "Conectar correos";
  const wait = loading("Preparando tu código…");
  let state, template;
  try {
    [state, template] = await Promise.all([api("connect", { ticket, key: true }), fetch("gmail.js?v=2").then((response) => response.text())]);
  } catch (error) {
    return error.status === 403 ? expired("connect", ticket) : message("anton-oops", "La página no se abrió", "Revisa tu conexión y abre el enlace otra vez.");
  } finally {
    clearTimeout(wait);
  }
  const senders = el("input", { type: "text", placeholder: "avisos@mibanco.com", id: "senders", autocomplete: "off" });
  const code = () => template.replace("__SERVER__", state.url).replace("__KEY__", state.key).replace("__SENDERS__", senders.value.replace(/[^\w@.,+\-\s]/g, ""));
  const told = el("p", { "aria-live": "polite" }, "Esperando a que ejecutes el código. Deja esta página abierta."), waiting = el("section", { class: "card waiting" }, el("span", { class: "pulse" }), told);
  const steps = [
    ["Copia el código de Anton", [el("p", {}, "Es un texto que pegas en tu cuenta de Google. Busca los avisos de tu banco y se los pasa a Anton. Los correos con claves temporales no salen de tu Gmail."),
      el("p", { class: "muted" }, "Google te va a pedir acceso completo a tu Gmail, porque no ofrece uno para un solo remitente. El código solo lee: no borra ni escribe correos."),
      copyButton("Copiar código", code, "Código copiado. Ahora pégalo en Apps Script.", () => show(1)),
      el("details", {}, el("summary", {}, "¿Tu banco no es de los más usados?"), el("p", { class: "muted" }, "Los bancos más usados de Ecuador ya están incluidos. Si falta el tuyo, escribe la dirección de sus avisos antes de copiar."), el("label", { class: "muted", for: "senders" }, "Dirección de los avisos"), senders)]],
    ["Pégalo en Apps Script", [el("p", {}, "Ábrelo con el Gmail donde llegan los avisos de tu banco."), el("a", { class: "btn btn-accent", href: "https://script.google.com/create", target: "_blank", rel: "noopener" }, "Abrir Apps Script"),
      el("p", { class: "then" }, "Verás un editor como este:"), mock("editor", el("div", { class: "bar" }, el("span", {}, "💾"), here("▷ Ejecutar"), el("span", {}, "connect")), el("div", { class: "lines" }, el("pre", {}, "function myFunction() {\n\n}"), here("Borra esto y pega aquí"))),
      el("ol", {}, el("li", {}, "Haz clic en esas líneas, selecciona todo con ", el("kbd", {}, "Ctrl A"), " y pega con ", el("kbd", {}, "Ctrl V"), "."), el("li", {}, "Guarda con ", el("kbd", {}, "Ctrl S"), "."), el("li", {}, "Elige Ejecutar.")),
      button("Ya elegí Ejecutar", () => show(2))]],
    ["Da el permiso", [el("p", {}, "Google dirá que no verificó la app. Es normal: el código está en tu propia cuenta y lo ejecutas tú."),
      mock("warning", el("b", {}, "Google no ha verificado esta aplicación"), el("span", {}, "Configuración avanzada"), here("Ir a Proyecto sin título (no segura)")),
      el("ol", {}, el("li", {}, "Elige Revisar permisos y tu cuenta."), el("li", {}, "Elige Configuración avanzada y luego Ir a Proyecto sin título."), el("li", {}, "Elige Permitir. Si salen casillas, márcalas todas.")),
      el("p", { class: "muted" }, "Quita el permiso cuando quieras en myaccount.google.com/permissions.")]],
  ];
  const holders = steps.map(([title, body], index) => el("section", { class: "card step" }, el("button", { type: "button", class: "head-step", onclick: () => show(index) }, el("span", { class: "num" }, el("span", {}, index + 1), icon("check")), el("h2", {}, title)), el("div", { class: "fold" }, el("div", {}, body))));
  function show(current, moved = true) {
    holders.forEach((holder, index) => {
      holder.classList.toggle("open", index === current);
      holder.classList.toggle("past", index < current);
      holder.querySelector(".head-step").setAttribute("aria-expanded", String(index === current));
      holder.querySelector(".fold").inert = index !== current;
    });
    if (moved) holders[current]?.querySelector(".head-step").focus({ preventScroll: true });
  }
  const onPhone = matchMedia("(pointer: coarse)").matches;
  app.classList.add("setup");
  app.replaceChildren(...[el("header", { class: "month" }, el("h1", { class: "says" }, "Conecta los avisos de tu banco"), el("p", { class: "muted" }, "3 pasos, unos 3 minutos. Se hace una sola vez.")),
    ...(onPhone ? [el("section", { class: "card" }, el("p", { class: "says" }, "Necesitas una compu"), el("p", { class: "muted" }, "Abre WhatsApp Web, entra a este grupo y elige Conectar correos."))] : holders), waiting]);
  show(0, false);
  const watch = async () => {
    const now = await api("connect", { ticket }).catch(() => null);
    if (now?.arrived || now?.synced) show(steps.length, false);
    if (now?.synced) {
      waiting.classList.add("ready");
      told.textContent = `${now.moves ? `${count(now.moves, "movimiento leído", "movimientos leídos")}.` : "Gmail conectado."} Ya puedes cerrar esta página: Anton te escribe en el grupo.`;
      return null;
    }
    if (now?.arrived) told.textContent = `Leyendo tus avisos: ${now.read} hasta ahora. Puede tardar unos 10 minutos. Ya puedes cerrar esta página.`;
    return setTimeout(watch, 3000);
  };
  return watch();
}

const link = new URLSearchParams(location.hash.slice(1));
if (link.has("connect")) connectMail(link.get("connect"));
else {
  history.replaceState(null, "", location.pathname);
  openAccounts(link.get("page"));
}
