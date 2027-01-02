const SVG = "http://www.w3.org/2000/svg";
const ICONS = {
  calendar: ["M8 3v4M16 3v4M4 10h16", "M6 5h12a2 2 0 0 1 2 2v11a2 2 0 0 1-2 2H6a2 2 0 0 1-2-2V7a2 2 0 0 1 2-2z"],
  checklist: ["M4 6.5l1.5 1.5L8.5 5M4 16.5l1.5 1.5 3-3M12.5 7H20M12.5 17H20"],
  quiz: ["M12 3a9 9 0 1 0 0 18 9 9 0 0 0 0-18z", "M9.6 9.3a2.5 2.5 0 0 1 4.9.7c0 1.7-2.5 2.1-2.5 3.7M12 16.9v.01"],
  table: ["M6 4h12a2 2 0 0 1 2 2v12a2 2 0 0 1-2 2H6a2 2 0 0 1-2-2V6a2 2 0 0 1 2-2z", "M4 10h16M10 10v10"],
  people: ["M9 11a3.5 3.5 0 1 0 0-7 3.5 3.5 0 0 0 0 7z", "M3 20c0-3.3 2.7-5.5 6-5.5s6 2.2 6 5.5M16 4.3a3.5 3.5 0 0 1 0 6.4M17.5 14.9c2.1.7 3.5 2.6 3.5 5.1"],
  list: ["M9 6h11M9 12h11M9 18h11M4.5 6v.01M4.5 12v.01M4.5 18v.01"],
  text: ["M5 6h14M5 12h14M5 18h8"],
  roles: ["M4 7h9M19 7h1M4 17h1M11 17h9", "M16 9.5a2.5 2.5 0 1 0 0-5 2.5 2.5 0 0 0 0 5zM8 19.5a2.5 2.5 0 1 0 0-5 2.5 2.5 0 0 0 0 5z"],
  fund: ["M6 6h11a2 2 0 0 1 2 2v1M6 6a2 2 0 0 0-2 2v9a3 3 0 0 0 3 3h11a2 2 0 0 0 2-2v-7a2 2 0 0 0-2-2H6a2 2 0 0 1 0-4z", "M16 14.5v.01"],
  clock: ["M12 4a8 8 0 1 0 0 16 8 8 0 0 0 0-16z", "M12 8v4.5l3 1.5"],
  check: ["M5 12.5l4.5 4.5L19 7.5"],
  cross: ["M6.5 6.5l11 11M17.5 6.5l-11 11"],
  back: ["M14.5 6l-6 6 6 6"],
  down: ["M6 9.5l6 6 6-6"],
  sound: ["M4 9.5v5h3.5L12 18.5v-13L7.5 9.5z", "M15.5 9a4.2 4.2 0 0 1 0 6M18 6.5a7.8 7.8 0 0 1 0 11"],
  muted: ["M4 9.5v5h3.5L12 18.5v-13L7.5 9.5z", "M16 9.5l5 5M21 9.5l-5 5"],
};

export function el(tag, attrs = {}, ...kids) {
  const node = document.createElement(tag);
  for (const [key, value] of Object.entries(attrs)) {
    if (key === "class") node.className = value;
    else if (key.startsWith("on")) node.addEventListener(key.slice(2), value);
    else if (key === "vars") Object.entries(value).forEach(([name, to]) => node.style.setProperty(`--${name}`, to));
    else if (value !== false && value != null) node.setAttribute(key, value === true ? "" : value);
  }
  node.append(...kids.flat(Infinity).filter((kid) => kid != null && kid !== false).map((kid) => (kid.nodeType ? kid : String(kid))));
  return node;
}

export function icon(name) {
  const svg = document.createElementNS(SVG, "svg");
  svg.setAttribute("viewBox", "0 0 24 24");
  svg.setAttribute("class", "i");
  svg.setAttribute("aria-hidden", "true");
  for (const d of ICONS[name]) {
    const path = document.createElementNS(SVG, "path");
    path.setAttribute("d", d);
    svg.append(path);
  }
  return svg;
}

export function show(...kids) {
  const app = document.getElementById("app");
  app.replaceChildren(...kids.flat().filter(Boolean));
  [...app.children].forEach((kid, i) => {
    kid.classList.add("enter");
    kid.style.setProperty("--at", Math.min(i, 5));
  });
}

export function head(title, group, mark) {
  return el("header", { class: "head" },
    el("div", { class: "isq", "aria-hidden": "true" }, mark),
    el("div", { class: "x" }, el("h1", {}, title), group ? el("p", { class: "meta" }, group) : null));
}

export function message(face, title, text, ...more) {
  document.title = title;
  show(el("section", { class: "message", role: "status" },
    el("img", { src: `${face}.svg`, alt: "", width: "88", height: "88" }), el("h1", { tabindex: "-1" }, title), el("p", {}, text), ...more));
  document.querySelector(".message h1").focus({ preventScroll: true });
}

const RICH = /(https?:\/\/[^\s<>«»"*]+)|(^|[^\p{L}\d*])\*{1,2}([^\s*](?:[^*\n]*[^\s*])?)\*{1,2}(?![\p{L}\d*])/gu;

export function rich(text) {
  const parts = [], said = String(text ?? "");
  let from = 0;
  for (const found of said.matchAll(RICH)) {
    parts.push(said.slice(from, found.index));
    if (found[1]) {
      const url = whole(found[1]);
      parts.push(link(url), found[1].slice(url.length));
    } else parts.push(found[2], el("b", {}, rich(found[3])));
    from = found.index + found[0].length;
  }
  return [...parts, said.slice(from)].filter((part) => part !== "");
}

function whole(url) {
  let kept = url.replace(/[.,;:!?'\]]+$/, "");
  while (kept.endsWith(")") && kept.split(")").length > kept.split("(").length) kept = kept.slice(0, -1).replace(/[.,;:!?]+$/, "");
  return kept;
}

export function plain(text) {
  return el("span", {}, rich(text)).textContent;
}

function link(url) {
  let place;
  try { place = new URL(url); } catch { return url; }
  const site = place.host.replace(/^www\./, ""), path = place.pathname.replace(/\/$/, "");
  const label = site.length + path.length < 34 ? site + path : site;
  return el("a", { href: url, target: "_blank", rel: "noopener noreferrer", title: url }, label);
}

export function count(n, one, many) {
  return `${n} ${n === 1 ? one : many}`;
}

export const COLORS = {
  "#346BF1": "Azul", "#CDB98A": "Arena", "#D4A28C": "Terracota", "#C99AAE": "Rosa", "#B5A8D6": "Lila", "#9FB4CC": "Celeste",
  "#9CBFA6": "Verde", "#D9D3CA": "Crema",
};

export function accent(hex) {
  const color = /^#[0-9a-f]{6}$/i.test(hex || "") ? hex.toUpperCase() : Object.keys(COLORS)[0];
  const [r, g, b] = [1, 3, 5].map((i) => parseInt(color.slice(i, i + 2), 16) / 255)
    .map((v) => (v <= 0.04045 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4));
  const bright = 0.2126 * r + 0.7152 * g + 0.0722 * b;
  const root = document.documentElement.style;
  root.setProperty("--accent", color);
  root.setProperty("--accent-2", `color-mix(in srgb, ${color} 85%, black)`);
  root.setProperty("--accent-ink", `color-mix(in srgb, ${color} ${bright < 0.25 ? 62 : 100}%, white)`);
  root.setProperty("--accent-bg", `color-mix(in srgb, ${color} 17%, var(--card))`);
  root.setProperty("--on-accent", bright > 0.22 ? "#000" : "#fff");
  return color;
}

const KEPT = "anton-page";

export function kept() {
  try { return sessionStorage.getItem(KEPT); } catch { return null; }
}

export function keep(payload) {
  try {
    if (payload) sessionStorage.setItem(KEPT, payload);
    else sessionStorage.removeItem(KEPT);
  } catch { return; }
}
