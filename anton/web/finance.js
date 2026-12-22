const app = document.getElementById("app");
const toastBox = document.getElementById("toast");
const MONTHS = ["ene", "feb", "mar", "abr", "may", "jun", "jul", "ago", "sep", "oct", "nov", "dic"];
const WEEKDAYS = ["dom", "lun", "mar", "mié", "jue", "vie", "sáb"];
const TABS = { summary: "Resumen", moves: "Movimientos", found: "Detectado" };
const ICONS = { Supermercado: "🛒", "Comida fuera": "🍽️", "Café y snacks": "☕", Transporte: "🚕", Universidad: "🎓", Suscripciones: "🔁",
  Salud: "💊", Ocio: "🎬", Compras: "🛍️", Casa: "🏠", "Celular e internet": "📱", Transferencias: "🤝", Ahorro: "🐖", Efectivo: "💵", Otros: "•" };
const KIND_ICONS = { cash: "🏧", in: "💸", own: "🔄", saving: "🐖", card: "💳", refund: "↩️" };
const KIND_NAMES = { cash: "Cajero", in: "Transferencia recibida", own: "Entre tus cuentas", saving: "Ahorro", card: "Pago de tarjeta", refund: "Reverso" };
const view = { tab: "summary", length: 14, day: null, month: 2, category: null, open: null, limit: 40 };
let data;

function el(tag, attributes = {}, ...children) {
  const node = document.createElement(tag);
  for (const [name, value] of Object.entries(attributes)) {
    if (name === "class") node.className = value;
    else if (name === "width" || name === "height") node.style[name] = value;
    else if (name.startsWith("on")) node.addEventListener(name.slice(2), value);
    else if (value !== false && value != null) node.setAttribute(name, value === true ? "" : value);
  }
  node.append(...children.flat(2).filter((child) => child != null && child !== false).map((child) => (child.nodeType ? child : String(child))));
  return node;
}

const dateOf = (iso) => { const [year, month, day] = new Date(iso).toLocaleDateString("en-CA", { timeZone: data.zone }).slice(0, 10).split("-").map(Number); return { year, month, day, weekday: new Date(Date.UTC(year, month - 1, day)).getUTCDay() }; };
const date = (iso) => { const d = dateOf(iso); return `${d.day} ${MONTHS[d.month - 1]}`; };
const weekday = (iso) => `${WEEKDAYS[dateOf(iso).weekday]} ${date(iso)}`;
const plural = (n, one, many) => `${n} ${n === 1 ? one : many}`;
const list = (items) => (items.length < 2 ? items.join("") : `${items.slice(0, -1).join(", ")} y ${items.at(-1)}`);
const daysBetween = (from, to) => { const [a, b] = [dateOf(from), dateOf(to)]; return Math.max(1, Math.round((Date.UTC(b.year, b.month - 1, b.day) - Date.UTC(a.year, a.month - 1, a.day)) / 864e5)); };

function money(value) {
  const rounded = Math.round(Math.abs(value) * 100) / 100;
  const digits = Number.isInteger(rounded) ? 0 : 2;
  return `${value < -0.004 ? "-" : ""}$${rounded.toLocaleString("en-US", { minimumFractionDigits: digits, maximumFractionDigits: digits })}`;
}
const about = (value) => `~${money(Math.round(value))}`;

async function api(name, body = {}) {
  const response = await fetch(`api/finance/${name}`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
  const answer = await response.json().catch(() => ({}));
  if (!response.ok) throw Object.assign(new Error(answer.error || "Sin conexión"), { status: response.status });
  return answer;
}

function toast(text, undo) {
  toastBox.replaceChildren(el("span", {}, text), undo ? el("button", { type: "button", onclick: () => { toastBox.classList.remove("on"); undo(); } }, "Deshacer") : "");
  toastBox.classList.add("on");
  clearTimeout(toastBox.timer);
  toastBox.timer = setTimeout(() => toastBox.classList.remove("on"), undo ? 7000 : 4000);
}

async function change(name, body) {
  try {
    data = await api(name, body);
    render();
    return data;
  } catch (error) {
    if (error.status === 403) return expired("page", null);
    toast("No se guardó. Revisa tu conexión e inténtalo otra vez.");
    return null;
  }
}

function card(title, side, ...children) {
  return el("section", { class: "card" }, title ? el("div", { class: "title" }, el("h2", {}, title), side || null) : null, ...children);
}

function pick(options, chosen, choose, label) {
  return el("div", { class: "pick", role: "group", "aria-label": label }, options.map(([value, name]) => el("button", {
    type: "button", "aria-pressed": String(value === chosen), onclick: () => { choose(value); render(); } }, name)));
}

function forecastCard() {
  const f = data.forecast, short = f.leftover !== null && f.leftover < 0, payday = f.payday;
  if (f.leftover === null) {
    return card(null, null, el("p", { class: "muted" }, "Gastas en promedio"), el("p", { class: "hero" }, `${about(f.everyday)} al día`),
      el("p", { class: "muted" }, "Con 2 semanas de movimientos y tu saldo te digo si llegas a fin de mes."));
  }
  const pace = `Gastas unos ${money(Math.round(f.everyday))} al día, sin contar pagos fijos${f.one_offs ? " ni compras grandes" : ""}.`;
  const perDay = money(Math.max(0, Math.floor(f.free / f.days)));
  if (short && f.free <= 0) {
    return card(null, null, el("p", { class: "muted" }, !f.from_balance ? `Gastaste más que tu último ${payday}, por` : data.bills.length ? "Te faltan para tus pagos fijos" : "Ya no te queda plata. Te pasaste por"),
      el("p", { class: "hero bad" }, about(-f.free)), el("p", { class: "muted" }, pace));
  }
  if (short) {
    return card(null, null, el("p", { class: "muted" }, "La plata se te acaba el"), el("p", { class: "hero bad" }, date(f.runs_out)),
      el("p", { class: "muted" }, `${payday ? `${plural(daysBetween(f.runs_out, f.until), "día", "días")} antes del ${payday}. ` : ""}Para llegar, gasta hasta ${perDay} al día.`));
  }
  const heading = !payday ? `En ${f.days} días te quedarán` : f.from_balance ? `Llegas al ${payday} del ${date(f.until)} con` : `De este ${payday} te sobrarán`;
  return card(null, null, el("p", { class: "muted" }, heading), el("p", { class: "hero" }, about(f.leftover)),
    el("p", { class: "muted" }, pace));
}

function balanceForm() {
  const input = el("input", { type: "text", inputmode: "decimal", placeholder: "240.50", "aria-label": "Cuánto tienes en el banco, en dólares" });
  const save = () => {
    const amount = parseFloat(input.value.replace(/[^\d.,]/g, "").replace(/,(\d{1,2})$/, ".$1").replace(/,/g, ""));
    if (Number.isNaN(amount)) { toast("Escribe el monto en números, por ejemplo 240.50."); return input.focus(); }
    return change("balance", { amount }).then((saved) => saved && toast(`Saldo guardado: ${money(amount)}`));
  };
  input.addEventListener("keydown", (event) => { if (event.key === "Enter") save(); });
  return el("div", { class: "asking" }, input, el("button", { class: "btn btn-accent", type: "button", onclick: save }, "Guardar saldo"));
}

function balances() {
  if (data.balance === null || view.editing) {
    return card("Saldo del banco", null, el("p", { class: "muted" }, "Tus correos no traen el saldo. Escríbelo una vez y desde ahí lo calculo con cada movimiento."), balanceForm());
  }
  const bank = el("section", { class: "card" }, el("span", { class: "muted" }, "Banco"), el("b", {}, money(data.balance)),
    data.stated ? el("button", { class: "btn btn-quiet sm", type: "button", onclick: () => { view.editing = true; render(); view.editing = false; } }, "Corregir saldo") : el("span", { class: "muted" }, "según tus correos"));
  if (data.wallet === null) return bank;
  return el("div", { class: "pair" }, bank, el("section", { class: "card" }, el("span", { class: "muted" }, "Billetera"), el("b", {}, about(data.wallet)),
    el("span", { class: "muted" }, "según tus retiros")));
}

function upcoming() {
  if (!data.bills.length) return null;
  const f = data.forecast;
  return card(f.payday ? `Antes del ${f.payday}` : "Próximos pagos", el("span", { class: "muted" }, money(data.bills.reduce((sum, bill) => sum + bill.amount, 0))),
    data.bills.map((bill) => el("div", { class: "row" }, el("div", { class: "x" }, bill.label, el("small", {}, weekday(bill.at))), el("span", { class: "n" }, money(bill.amount)))));
}

function dailyChart() {
  const days = data.days.slice(-view.length), chosen = days[view.day ?? days.length - 1] || days.at(-1);
  const top = Math.max(1, ...days.map((day) => day.bank + day.cash));
  const share = (value) => `${(value / top) * 100}%`;
  return card("Gasto por día", pick([[14, "14 días"], [28, "28 días"]], view.length, (value) => { view.length = value; view.day = null; }, "Cuántos días ver"),
    el("p", { class: "reading", "aria-live": "polite" }, `${weekday(chosen.at)}: ${money(chosen.bank)} del banco${chosen.cash ? ` y ${about(chosen.cash)} en efectivo` : ""}`),
    el("div", { class: "bars" }, days.map((day, index) => el("button", { type: "button", "aria-pressed": String(day === chosen),
      "aria-label": `${weekday(day.at)}: ${money(day.bank + day.cash)}`, onclick: () => { view.day = index; render(); } },
    day.bank ? el("i", { height: share(day.bank) }) : null, day.cash ? el("i", { class: "cash", height: share(day.cash) }) : null))),
    el("div", { class: "axis" }, el("span", {}, date(days[0].at)), el("span", {}, date(days.at(-1).at))),
    el("div", { class: "legend" }, el("span", {}, el("i", {}), "Banco"), el("span", {}, el("i", { class: "cash" }), "Efectivo (estimado)")));
}

function categoryChart() {
  const month = data.months[view.month], top = Math.max(1, ...month.categories.map(([, amount]) => amount));
  const total = month.categories.reduce((sum, [, amount]) => sum + amount, 0);
  return card("Por categoría", pick(data.months.map((each, index) => [index, MONTHS[dateOf(each.at).month - 1]]), view.month, (value) => { view.month = value; }, "Mes"),
    el("p", { class: "reading" }, total ? `${money(Math.round(total))} en total` : "Sin gastos este mes."),
    month.categories.map(([category, amount]) => el("button", { type: "button", class: `category${category === "Efectivo" ? " cash" : ""}`,
      onclick: () => { if (category === "Efectivo") go("found"); else { view.category = category; go("moves"); } } },
    el("span", {}, `${ICONS[category] || "•"} ${category}`), el("span", {}, money(Math.round(amount))),
    el("div", { class: "meter" }, el("i", { width: `${(amount / top) * 100}%` })))));
}

function summary() {
  return [forecastCard(), balances(), upcoming(), dailyChart(), categoryChart()];
}

function describe(move) {
  if (move.canceled) return "Anulado: no cuenta";
  if (move.settles) return move.settles;
  if (move.share) return `Entre ${move.people}, tu parte ${money(move.share)}`;
  if (move.kind !== "spend") return KIND_NAMES[move.kind];
  return move.fixed ? `${move.category} · pago fijo` : move.category;
}

async function recategorize(move, category) {
  const saved = await change("category", { label: move.label, category });
  if (saved) toast(`${move.label} pasó a ${category}`, () => change("category", { label: move.label, category: saved.before ?? null }));
}

function moves() {
  const all = data.moves.filter((move) => !view.category || (move.category === view.category && move.spend));
  const rows = [];
  let day = "";
  for (const move of all.slice(0, view.limit)) {
    if (weekday(move.at) !== day) rows.push(el("div", { class: "day" }, day = weekday(move.at)));
    const editable = move.kind === "spend" && !move.canceled;
    const icon = KIND_ICONS[move.kind] || ICONS[move.category] || "•";
    rows.push(el(editable ? "button" : "div", { class: "row", ...(editable ? { type: "button", "aria-expanded": String(view.open === move.id),
      onclick: () => { view.open = view.open === move.id ? null : move.id; render(); } } : {}) },
    el("span", { "aria-hidden": "true" }, icon), el("div", { class: "x" }, move.label, el("small", {}, describe(move))),
    el("span", { class: `n${move.canceled ? " off" : move.in ? " in" : ""}` }, `${move.in ? "+" : ""}${money(move.amount)}`)));
    if (view.open === move.id) {
      rows.push(el("div", { class: "chips", role: "group", "aria-label": `Categoría de ${move.label}` }, data.categories.map((category) => el("button", {
        type: "button", "aria-pressed": String(category === move.category), onclick: () => recategorize(move, category) }, category))));
    }
  }
  return [
    view.category ? el("div", { class: "chips" }, el("button", { type: "button", "aria-pressed": "true", "aria-label": `Quitar filtro ${view.category}`,
      onclick: () => { view.category = null; render(); } }, `${view.category} ✕`)) : null,
    card(null, null, rows.length ? rows : el("p", { class: "muted" }, view.category ? `No hay gastos en ${view.category}.` : "Todavía no hay movimientos. Aparecen cuando llega un aviso de tu banco.")),
    all.length > view.limit ? el("button", { class: "btn btn-quiet block", type: "button", onclick: () => { view.limit += 60; render(); } }, `Ver ${Math.min(60, all.length - view.limit)} más`) : null,
  ];
}

async function discard(key, text) {
  if (await change("ignore", { key })) toast(text, () => change("restore", { key }));
}

const quietButton = (label, name, onclick) => el("button", { class: "btn btn-quiet sm", type: "button", "aria-label": `${label}: ${name}`, onclick }, label);

function found() {
  const { cash, fixed, splits, payday } = data;
  const paydays = payday && list(payday.days.map((day) => (day === 31 ? "el último día del mes" : `el ${day}`)));
  return [
    payday ? card(payday.name === "sueldo" ? "Sueldo" : "Depósito fijo", el("span", { class: "muted" }, money(payday.amount)),
      el("div", { class: "row" }, el("div", { class: "x" }, `Llega ${paydays}`, el("small", {}, `${payday.name === "sueldo" ? "" : `${payday.label} · `}El próximo es el ${date(payday.next)}`)),
        quietButton("Quitar", payday.label, () => discard(`payday:${payday.label}`, `${payday.label} ya no marca tu mes`)))) : null,
    card("Pagos fijos", fixed.length ? el("span", { class: "muted" }, `${money(fixed.reduce((sum, item) => sum + item.amount, 0))} al mes`) : null,
      fixed.length ? fixed.map((item) => el("div", { class: "row" }, el("div", { class: "x" }, `${item.label} · ${money(item.amount)}`,
        el("small", {}, `El ${item.day} de cada mes · ${plural(item.times, "cobro", "cobros")}`)),
      quietButton("Quitar", item.label, () => discard(`fixed:${item.label}`, `${item.label} salió de pagos fijos`))))
        : el("p", { class: "muted" }, "Aparecen cuando algo se cobra 2 meses seguidos.")),
    card("Efectivo", cash.spans.length > 2 ? el("span", { class: "muted" }, `${about(cash.week)} por semana`) : null,
      el("p", { class: "muted" }, "Cuando vuelves al cajero, cuento el retiro anterior como gastado."),
      cash.spans.map((span) => el("div", { class: "row" }, el("div", { class: "x" }, `Retiro del ${date(span.at)}`,
        el("small", {}, span.open ? "En uso" : `Duró ${plural(span.days, "día", "días")}`)), el("span", { class: "n" }, money(span.amount))))),
    card("Compras divididas", null, splits.length ? splits.map((split) => el("div", { class: "row" }, el("div", { class: "x" },
      `${split.label} · ${money(split.amount)} entre ${split.people}`, el("small", {}, `${list(split.paid.map((paid) => `${paid.name} te pagó ${money(paid.amount)} el ${date(paid.at)}`))}. ${split.missing > 0
        ? `Falta${split.missing > 1 ? "n" : ""} ${plural(split.missing, "persona", "personas")}.` : "Ya te pagaron."}`)),
    quietButton("Quitar", split.label, () => discard(`split:${split.id}`, `${split.label} cuenta completo: ${money(split.amount)}`))))
      : el("p", { class: "muted" }, "Aparecen cuando alguien te transfiere su parte exacta de una compra.")),
    data.unread.length ? card("Avisos que no entendí", el("span", { class: "muted" }, plural(data.unread.length, "formato", "formatos")),
      el("p", { class: "muted" }, "Este es el formato, sin tus datos. Cópialo para quien programa a Anton."),
      el("pre", { class: "shape" }, data.unread.map((notice) => notice.shape).join("\n\n———\n\n")),
      el("button", { class: "btn btn-quiet", type: "button", onclick: () => copy(data.unread.map((notice) => notice.shape).join("\n\n———\n\n"), "Formato copiado") }, "Copiar formato")) : null,
    data.ignored.length ? el("button", { class: "btn btn-quiet block", type: "button", onclick: () => change("restore").then((saved) => saved && toast("Correcciones deshechas")) },
      `Deshacer ${plural(data.ignored.length, "corrección", "correcciones")}`) : null,
    card("Correos", null, el("p", { class: "muted" }, `${data.mail_at ? `Último envío: ${date(data.mail_at)}. ` : ""}Guardo monto, comercio y fecha; el resto del correo se descarta.${data.skipped
      ? ` Omití ${plural(data.skipped, "correo", "correos")} con códigos de seguridad.` : ""}`), forgetButton()),
  ];
}

function forgetButton() {
  const button = el("button", { class: "btn btn-quiet danger", type: "button", onclick: () => {
    if (button.dataset.sure) return api("forget").then(() => message("Listo", "Borré tus movimientos y dejé de leer tus correos.")).catch(() => toast("No se borró. Revisa tu conexión e inténtalo otra vez."));
    button.dataset.sure = "yes";
    button.textContent = "Sí, borrar mis movimientos";
    return setTimeout(() => { delete button.dataset.sure; button.textContent = "Borrar todo"; }, 5000);
  } }, "Borrar todo");
  return el("div", { class: "asking" }, button);
}

async function copy(text, done) {
  try {
    await navigator.clipboard.writeText(text);
  } catch {
    const area = el("textarea", {}, text);
    document.body.append(area);
    area.select();
    document.execCommand("copy");
    area.remove();
  }
  toast(done);
}

function go(tab) {
  view.tab = tab;
  view.open = null;
  view.limit = 40;
  render();
  scrollTo(0, 0);
}

function render() {
  const focused = document.activeElement?.getAttribute("aria-label");
  const names = Object.keys(TABS), bar = el("div", { class: "v-seg", role: "tablist", "data-ready": true }, el("span", { class: "ind" }),
    names.map((name) => el("button", { type: "button", role: "tab", "aria-selected": String(name === view.tab), onclick: () => { view.category = null; go(name); } }, TABS[name])));
  bar.style.setProperty("--seg-n", names.length);
  bar.style.setProperty("--seg-at", names.indexOf(view.tab));
  app.replaceChildren(el("nav", { class: "tabs" }, bar), ...{ summary, moves, found }[view.tab]().filter(Boolean));
  if (focused) [...app.querySelectorAll("[aria-label]")].find((node) => node.getAttribute("aria-label") === focused)?.focus({ preventScroll: true });
}

function message(title, text, action) {
  app.replaceChildren(el("section", { class: "card done-msg" }, el("h2", {}, title), el("p", { class: "muted" }, text), action || null));
}

function expired(kind, ticket) {
  if (!ticket) return message("Este enlace venció", "Escríbele «abre mis cuentas» a Anton y te manda uno nuevo.");
  const button = el("button", { class: "btn btn-accent block", type: "button", onclick: async () => {
    button.disabled = true;
    try {
      await api("renew", { ticket, kind });
      message("Enlace enviado", "Ábrelo desde tu grupo en WhatsApp.");
    } catch (error) {
      if (error.status === 403) return message("Este enlace ya no sirve", "Escríbele «abre mis cuentas» a Anton y te manda uno nuevo.");
      button.disabled = false;
      toast("No se envió. Revisa tu conexión e inténtalo otra vez.");
    }
    return null;
  } }, "Pedir enlace nuevo");
  return message("Este enlace venció", "Cada enlace se abre en un solo teléfono y dura 24 horas.", el("div", { class: "asking" }, button));
}

async function openAccounts(ticket) {
  try {
    data = ticket ? await api("open", { ticket }).catch((error) => { if (error.status === 403) return api("page"); throw error; }) : await api("page");
  } catch (error) {
    if (error.status === 403) return expired("page", ticket);
    return message("No se pudo abrir", "Revisa tu conexión e inténtalo otra vez.", el("div", { class: "asking" },
      el("button", { class: "btn btn-accent block", type: "button", onclick: () => openAccounts(ticket) }, "Abrir otra vez")));
  }
  if (TABS[data.tab]) view.tab = data.tab;
  return render();
}

const step = (number, title, ...children) => el("section", { class: "card step" }, el("span", { class: "num", "aria-hidden": "true" }, number), el("h2", {}, title), ...children);

async function connectMail(ticket) {
  document.title = "Conectar correos";
  let state, template;
  try {
    [state, template] = await Promise.all([api("connect", { ticket, key: true }), fetch("gmail.js?v=1").then((response) => response.text())]);
  } catch (error) {
    return error.status === 403 ? expired("connect", ticket) : message("No se pudo abrir", "Revisa tu conexión y abre el enlace otra vez.");
  }
  const senders = el("input", { type: "text", placeholder: "avisos@mibanco.com", "aria-label": "Dirección desde la que escribe tu banco" });
  const program = () => template.replace("__SERVER__", state.url).replace("__KEY__", state.key)
    .replace("__SENDERS__", senders.value.replace(/[^\w@.,+\-\s]/g, ""));
  const light = el("span", { class: "pulse" }), told = el("p", { class: "muted", "aria-live": "polite" }, "Esperando el primer correo. Deja esta página abierta.");
  const waiting = el("section", { class: "card waiting" }, light, told);
  const onPhone = matchMedia("(pointer: coarse)").matches;
  app.replaceChildren(...[
    el("header", { class: "head" }, el("div", {}, el("h1", {}, "Conecta tu banco"), el("p", { class: "meta" }, "3 minutos, una sola vez"))),
    onPhone ? el("section", { class: "card" }, el("p", {}, "Hazlo en una computadora: abre WhatsApp Web, entra a este grupo y toca el mismo botón.")) : null,
    step(1, "Copia el programa", el("p", { class: "muted" }, "Vive en tu Google y manda a Anton solo los avisos de tu banco. Los correos con códigos de seguridad no salen de tu Gmail."),
      el("button", { class: "btn btn-accent", type: "button", onclick: () => copy(program(), "Programa copiado") }, "Copiar programa"),
      el("details", {}, el("summary", {}, "¿Tu banco escribe desde otra dirección?"), el("p", { class: "muted" }, "Ya busco los bancos más usados de Ecuador. Si el tuyo falta, escribe la dirección que ves en sus avisos, antes de copiar."), senders)),
    step(2, "Pégalo en Google", el("ol", {}, el("li", {}, "Abre Google Apps Script con la cuenta de Gmail donde llegan los avisos."), el("li", {}, "Borra lo que aparece y pega el programa."), el("li", {}, "Pulsa Guardar 💾 y luego Ejecutar ▷.")),
      el("a", { class: "btn btn-accent", href: "https://script.google.com/create", target: "_blank", rel: "noopener" }, "Abrir Apps Script")),
    step(3, "Dale permiso", el("ol", {}, el("li", {}, "Elige tu cuenta."), el("li", {}, "Google avisa que no verificó la app, porque el programa es tuyo. Pulsa Configuración avanzada y luego Ir a Proyecto sin título."), el("li", {}, "Pulsa Permitir.")),
      el("p", { class: "muted" }, "Google lo muestra como acceso completo a tu Gmail. El programa solo lee, y el permiso es suyo, no de Anton. Lo quitas cuando quieras en myaccount.google.com/permissions.")),
    waiting].filter(Boolean));
  const watch = async () => {
    const now = await api("connect", { ticket }).catch(() => null);
    if (now?.synced) {
      waiting.classList.add("ready");
      told.textContent = now.moves ? `Listo. Leí ${plural(now.moves, "movimiento", "movimientos")}. Anton te escribe en el grupo.` : "Listo, tu Gmail está conectado. Anton te escribe en el grupo.";
      return null;
    }
    if (now?.arrived) told.textContent = `Leyendo tus correos: ${plural(now.read, "aviso", "avisos")} hasta ahora.`;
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
