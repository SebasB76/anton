import { COLORS, accent, count, el, head, icon, keep, message, rich, show } from "./ui.js?v=10";

const SPENT = "Este enlace ya no sirve. Pídeme otro por WhatsApp.";
const MOST = 20, SPARE = 24;

function toggle(role, id, changed) {
  const button = el("button", { class: "tg", id, type: "button", role: "switch", "aria-checked": String(role.on), "aria-label": role.t,
    onclick: () => {
      role.on = !role.on;
      button.setAttribute("aria-checked", String(role.on));
      changed();
    } });
  return button;
}

function understood(brain) {
  if (!brain) return null;
  const text = el("p", { class: "brain", id: "brain" }, rich(brain));
  text.classList.add("cut");
  const more = el("button", { class: "reveal", type: "button", "aria-expanded": "false", "aria-controls": "brain", onclick: () => {
    const open = !text.classList.toggle("cut");
    more.setAttribute("aria-expanded", String(open));
    more.firstChild.data = open ? "Ver menos" : "Ver todo";
  } }, "Ver todo", icon("down"));
  requestAnimationFrame(() => {
    if (text.scrollHeight > text.clientHeight + SPARE) return;
    text.classList.remove("cut");
    more.remove();
  });
  return [text, more];
}

export function config(d) {
  document.title = "Mis cargos";
  const roles = (d.roles || []).map((role) => ({ ...role })), added = [];
  const every = () => [...roles, ...added];
  let color = accent(d.c), saving = false, drawn = 0;

  const total = el("p", { class: "total", role: "status" });
  const tell = () => {
    const on = every().filter((role) => role.on).length;
    total.textContent = on ? count(on, "cargo prendido", "cargos prendidos") : "Sin cargos";
  };
  const list = el("div", {});
  const row = (role, extra) => {
    const id = `role-${++drawn}`;
    return el("div", { class: "sw" }, el("label", { class: "x", for: id }, el("span", {}, role.t),
      role.n ? el("span", { class: "n" }, role.n) : null), extra, toggle(role, id, tell));
  };
  list.append(...roles.map((role) => row(role)));

  const error = el("p", { class: "err", role: "alert" }), refused = el("p", { class: "err", role: "alert" });
  const input = el("input", { type: "text", id: "role", placeholder: "Avisar cumpleaños", maxlength: "120", enterkeyhint: "done", autocomplete: "off" });
  const add = () => {
    const t = input.value.replace(/\s+/g, " ").trim();
    if (!t) return input.focus();
    const at = every().findIndex((role) => role.t.toLowerCase() === t.toLowerCase()), same = every()[at];
    refused.textContent = same?.on ? `«${same.t}» ya está en la lista.` : !same && added.length === MOST ? `Van ${MOST} cargos nuevos. Guarda y pídeme otra página para sumar más.` : "";
    if (refused.textContent) return;
    input.value = "";
    if (same) return list.children[at].querySelector(".tg").click();
    const role = { t, on: true };
    added.push(role);
    const line = row(role, el("button", { class: "drop", type: "button", "aria-label": `Quitar «${t}»`, onclick: () => {
      added.splice(added.indexOf(role), 1);
      line.remove();
      tell();
      input.focus();
    } }, icon("cross")));
    line.classList.add("appear");
    list.append(line);
    tell();
  };
  input.addEventListener("keydown", (e) => { if (e.key === "Enter" && !e.isComposing) { e.preventDefault(); add(); } });

  const fix = el("textarea", { id: "fix", placeholder: "Marta no es la profe, es la tutora", maxlength: "500", rows: "2" });
  const choice = (value, title, note) => el("label", { class: "choice" },
    el("input", { type: "radio", name: "mode", value, checked: (d.mode === "yolo") === (value === "yolo") }),
    el("span", { class: "x" }, el("b", {}, title), el("span", { class: "n" }, note)));
  const modes = el("div", { class: "choices", role: "radiogroup", "aria-labelledby": "mode" },
    choice("normal", "Pregunto antes", "Propongo algo y espero a que digan que sí."),
    choice("yolo", "Modo yolo", "Hago las cosas y les cuento después."));

  const named = el("span", { class: "d" }, COLORS[color] || "");
  const shades = COLORS[color] ? Object.keys(COLORS) : [color, ...Object.keys(COLORS)];
  const swatches = el("div", { class: "colors", role: "radiogroup", "aria-labelledby": "shade" }, shades.map((shade) => {
    const name = COLORS[shade] || "El de ahora";
    const pick = el("input", { type: "radio", name: "color", value: shade, "aria-label": name, checked: shade === color, vars: { shade }, onchange: () => {
      color = accent(shade);
      named.textContent = name;
    } });
    return pick;
  }));

  const save = el("button", { class: "btn btn-accent", type: "button", onclick: submit }, "Guardar");

  async function submit() {
    if (saving) return;
    if (input.value.trim()) add();
    saving = true;
    refused.textContent = "";
    parts.forEach((part) => { part.inert = true; });
    const kept = every().filter((role) => role.on).map((role) => role.t);
    error.textContent = "";
    save.setAttribute("aria-busy", "true");
    save.textContent = "Guardando…";
    const wrote = fix.value.trim();
    const body = { kind: "group", roles: roles.map(({ t, on }) => ({ t, on })), add: added.filter((role) => role.on).map((role) => role.t),
      fix: wrote, mode: modes.querySelector(":checked").value, color };
    let failed = "", told = true;
    try {
      const res = d.box ? await fetch(`api/save/${encodeURIComponent(d.box)}`,
        { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) }) : { status: 410 };
      if (!res.ok) failed = res.status === 410 ? SPENT : "No pude guardar. Intenta otra vez en un rato.";
      else told = (await res.json()).told !== false;
    } catch {
      failed = "No pude guardar. Revisa tu internet e intenta otra vez.";
    }
    if (!failed) return saved(kept, told);
    saving = false;
    parts.forEach((part) => { part.inert = false; });
    save.removeAttribute("aria-busy");
    save.textContent = "Guardar";
    error.textContent = failed;
  }

  function saved(on, told) {
    keep(null);
    message("anton-happy", "Listo, ya quedó", `${told ? `Ya le conté ${d.g ? `a «${d.g}»` : "al grupo"}.` : "No pude avisarle al grupo, pero tus cambios sí se guardaron."} Puedes cerrar esta página.`,
      on.length ? el("div", { class: "card sec" }, el("h2", {}, "Me encargo de"), el("ul", { class: "rows" }, on.map((role) => el("li", {},
        el("span", { class: "dot on", "aria-hidden": "true" }, icon("check")), el("div", { class: "x" }, role))))) : null);
    scrollTo(0, 0);
  }

  tell();
  const parts = [
    el("section", { class: "card sec" }, el("h2", {}, "De qué me encargo"), list,
      el("label", { class: "lb", for: "role" }, "Otro cargo"),
      el("div", { class: "add" }, input, el("button", { class: "btn btn-quiet", type: "button", onclick: add }, "Agregar")), refused),
    el("section", { class: "card sec" }, d.brain ? el("h2", {}, "Lo que entendí del grupo") : null, understood(d.brain),
      el("label", { class: "lb", for: "fix" }, "¿Entendí algo mal?"), fix),
    el("section", { class: "card sec" }, el("h2", { id: "mode" }, "Antes de hacer algo"), modes),
    el("section", { class: "card sec" }, el("h2", { id: "shade" }, "Color de mis páginas", named), swatches),
  ];
  show(head("Mis cargos", d.g, icon("roles")), parts,
    el("div", { class: "savebar" }, error, el("div", {}, total, save)));
}
