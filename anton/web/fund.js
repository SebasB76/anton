import { count, el, head, icon, keep, message, show } from "./ui.js?v=11";

const MONTHS = ["enero", "febrero", "marzo", "abril", "mayo", "junio", "julio", "agosto", "septiembre", "octubre", "noviembre", "diciembre"];
const SPOKEN = { paid: "pagado", pending: "por confirmar", owed: "debe" };
const REST = 3000, SPIN = 500;

const money = (cents) => `${cents < 0 ? "−" : ""}$${(Math.abs(cents) / 100).toLocaleString("en-US", { minimumFractionDigits: cents % 100 ? 2 : 0, maximumFractionDigits: 2 })}`;
const capital = (text) => text[0].toUpperCase() + text.slice(1);
const day = (iso) => new Date(iso).toLocaleDateString("es-EC", { day: "numeric", month: "short", timeZone: "America/Guayaquil" }).replace(".", "");

class Refused extends Error {
  constructor(status) {
    super();
    this.status = status;
  }
}

export async function fund(d) {
  document.title = d.t;
  let data, busy = false;

  const api = async (name, body = {}) => {
    const response = await fetch(`api/fund/${name}`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ key: d.key, ...body }) });
    if (!response.ok) throw new Refused(response.status);
    return response.json();
  };
  const monthName = (month) => MONTHS[Number(month.slice(5)) - 1] + (month.slice(0, 4) === data.month.slice(0, 4) ? "" : ` de ${month.slice(0, 4)}`);
  const told = el("p", { class: "told", role: "status", tabindex: "-1" });
  const say = (text, failed = false) => {
    told.textContent = text;
    told.classList.toggle("bad", failed);
  };

  function expired() {
    keep(null);
    message("anton-oops", "Este enlace ya no sirve", "Cada enlace privado se abre en un solo teléfono y dura 30 días. Pídeme otro por WhatsApp.");
  }

  async function review(name, payment, button, row) {
    if (busy) return;
    busy = true;
    say("");
    row.setAttribute("aria-busy", "true");
    button.classList.add("working");
    const held = new Promise((done) => setTimeout(done, SPIN));
    try {
      const fresh = await api(name, { id: payment.id });
      await held;
      data = fresh;
      draw(false);
      say(`Pago de ${payment.name} ${name === "confirm" ? "confirmado" : "rechazado"}.${fresh.told ? "" : " No pude avisarle por WhatsApp."}`);
      told.focus({ preventScroll: true });
    } catch (error) {
      if (error.status === 403) return expired();
      if (error.status === 400) {
        data = await api("page").catch(() => data);
        draw(false);
        say("Ese pago ya estaba revisado. Actualicé la lista.");
        told.focus({ preventScroll: true });
      } else {
        say(`No pude guardar el pago de ${payment.name}. Revisa tu internet e inténtalo otra vez.`, true);
        row.removeAttribute("aria-busy");
        button.classList.remove("working");
      }
    } finally {
      busy = false;
    }
    return null;
  }

  function reject(payment, row) {
    let timer;
    const label = el("span", {}, "Rechazar");
    const rest = () => {
      clearTimeout(timer);
      button.classList.remove("armed");
      label.textContent = "Rechazar";
    };
    const button = el("button", { class: "btn btn-quiet", type: "button", "aria-label": `Rechazar el pago de ${payment.name}`, onblur: rest,
      onclick: () => {
        if (busy) return;
        if (button.classList.contains("armed")) {
          clearTimeout(timer);
          review("reject", payment, button, row());
          return;
        }
        button.classList.add("armed");
        label.textContent = "Toca otra vez";
        say(`Toca otra vez para rechazar el pago de ${payment.name}.`);
        timer = setTimeout(rest, REST);
      } }, label);
    return button;
  }

  function waiting() {
    if (!data.pending.length && !data.treasurer) return null;
    const rows = data.pending.map((payment) => {
      const row = el("li", {}, el("div", { class: "x" }, el("b", {}, payment.name),
        el("div", { class: "d" }, `${capital(monthName(payment.month))} · avisó el ${day(payment.at)}`), payment.note ? el("div", { class: "d" }, payment.note) : null),
      el("b", { class: "sum" }, money(payment.amount)));
      if (data.treasurer) {
        const confirm = el("button", { class: "btn btn-accent", type: "button", "aria-label": `Confirmar ${money(payment.amount)} de ${payment.name}`,
          onclick: () => review("confirm", payment, confirm, row) }, el("span", {}, "Confirmar pago"));
        row.append(el("div", { class: "pair" }, reject(payment, () => row), confirm));
      }
      return row;
    });
    return el("section", { class: "card sec waiting" }, el("h2", {}, "Pagos por confirmar", rows.length ? el("span", { class: "d" }, String(rows.length)) : null), told,
      rows.length ? el("ul", { class: "rows" }, rows) : el("p", { class: "d" }, "No hay pagos por confirmar. Cuando alguien me diga que pagó, sale aquí."));
  }

  function cell(person, month) {
    const found = person.months[month];
    if (!found) return el("td", {}, el("span", { class: "none", "aria-hidden": "true" }, "–"), el("span", { class: "sr-only" }, "sin cuota"));
    return el("td", {}, el("span", { class: `state ${found.state}` }, found.state === "owed" ? money(found.amount) : icon(found.state === "paid" ? "check" : "clock"),
      el("span", { class: "sr-only" }, found.state === "owed" ? " debe" : ` ${SPOKEN[found.state]} ${money(found.amount)}`)));
  }

  function grid() {
    const title = data.everyone ? "Cuotas por mes" : "Tus cuotas";
    if (!data.people.length) {
      return el("section", { class: "card sec" }, el("h2", {}, "Cuotas por mes"),
        el("p", { class: "d" }, data.everyone ? "Todavía no hay nadie que ponga la cuota." : "Lo que debe cada uno va por privado. Pregúntame cuánto debes y te mando tu página."));
    }
    const table = el("div", { class: "tbl months", tabindex: "0", role: "region", "aria-label": title }, el("table", {},
      el("thead", {}, el("tr", {}, el("th", { scope: "col" }, "Persona"), data.months.map((month) => el("th", { scope: "col", "aria-label": capital(monthName(month)), "aria-current": month === data.month ? "date" : null },
        capital(MONTHS[Number(month.slice(5)) - 1].slice(0, 3)), month.slice(0, 4) === data.month.slice(0, 4) ? null : el("small", {}, month.slice(0, 4)))))),
      el("tbody", {}, data.people.map((person) => el("tr", {}, el("th", { scope: "row" }, el("span", { class: "who" }, person.name),
        el("span", { class: person.debt ? "debt" : "clear" }, person.debt ? `Debe ${money(person.debt)}` : "Al día")), data.months.map((month) => cell(person, month)))))));
    requestAnimationFrame(() => { table.scrollLeft = table.scrollWidth; });
    return el("section", { class: "card sec" }, el("h2", {}, title), table, el("ul", { class: "legend", "aria-hidden": "true" },
      el("li", {}, el("span", { class: "state paid" }, icon("check")), "Pagado"), el("li", {}, el("span", { class: "state pending" }, icon("clock")), "Por confirmar"),
      el("li", {}, el("span", { class: "state owed" }, "$"), "Debe")));
  }

  function expenses() {
    return el("section", { class: "card sec" }, el("h2", {}, "Gastos", data.expenses.length ? el("span", { class: "d" }, count(data.expenses.length, "gasto", "gastos")) : null),
      data.expenses.length ? el("ul", { class: "rows" }, data.expenses.map((spent) => el("li", {}, el("div", { class: "x" }, spent.note,
        el("div", { class: "d" }, `${day(spent.at)} · lo anotó ${spent.author}`)), el("b", { class: "sum" }, money(spent.amount)))))
        : el("p", { class: "d" }, `Todavía no hay gastos. ${data.treasurer_name} me los dice y salen aquí.`));
  }

  function summary() {
    return el("section", { class: "card fund-sum" }, el("h2", {}, "Saldo del fondo"), el("p", { class: "amount" }, money(data.balance)),
      el("p", { class: "d" }, data.owed ? `Faltan ${money(data.owed)} por cobrar` : "No falta nada por cobrar"),
      el("p", { class: "d line" }, `Cuota de ${money(data.fee)} al mes, vence el ${data.due_day}. Lleva el fondo ${data.treasurer_name}.`),
      data.next_fee ? el("p", { class: "d" }, `Desde ${monthName(data.next_fee.month)} la cuota es ${money(data.next_fee.amount)}.`) : null);
  }

  function draw(entering = true) {
    show(head(d.t, d.g, icon("fund")), summary(), waiting(), grid(), expenses());
    if (!entering) document.querySelectorAll("#app > .enter").forEach((part) => part.classList.remove("enter"));
  }

  async function load() {
    try {
      data = await api("page");
    } catch (error) {
      if (error.status === 403) return expired();
      const retry = el("button", { class: "btn btn-accent", type: "button", onclick: () => { retry.disabled = true; load(); } }, "Abrir el fondo");
      return message("anton-oops", "El fondo no se abrió", "Revisa tu internet e inténtalo otra vez.", retry);
    }
    draw();
    return null;
  }
  await load();
}
