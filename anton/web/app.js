import { accent, el, icon, keep, kept, message } from "./ui.js?v=11";

const SCREENS = {
  config: () => import("./config.js?v=11"),
  dino: () => import("./dino.js?v=11"),
  fund: () => import("./fund.js?v=11"),
  games: () => import("./games.js?v=11"),
  older: () => import("./older.js?v=11"),
  page: () => import("./page.js?v=11"),
  rather: () => import("./rather.js?v=11"),
};
const MENU = { k: "games", t: "Minijuegos" };

function leaveGame() {
  if (history.state?.game) return history.back();
  history.replaceState({ game: MENU }, "", location.pathname);
  location.reload();
}

function exit() {
  const button = el("button", { type: "button", "aria-label": "Volver a los juegos", onclick: () => {
    button.disabled = true;
    leaveGame();
  } }, icon("back"), "Juegos");
  return el("nav", { class: "exit" }, button);
}

async function open(data, game) {
  const shown = game ? { ...data, ...game } : data, name = SCREENS[shown.k] ? shown.k : "page";
  const screen = (await SCREENS[name]())[name];
  if (shown.games && shown.k !== MENU.k) document.body.prepend(exit());
  screen(shown, (chosen) => {
    history.pushState({ game: chosen }, "", location.pathname);
    scrollTo(0, 0);
    open(data, chosen).catch(broken);
  });
}

function broken() {
  message("anton-oops", "No pude abrir esta página", "Pídemela otra vez por WhatsApp.");
}

async function decode(payload) {
  const b64 = payload.replace(/-/g, "+").replace(/_/g, "/");
  const bytes = Uint8Array.from(atob(b64 + "===".slice((b64.length + 3) % 4)), (c) => c.charCodeAt(0));
  const stream = new Blob([bytes]).stream().pipeThrough(new DecompressionStream("deflate-raw"));
  return JSON.parse(await new Response(stream).text());
}

async function main() {
  const sent = new URLSearchParams(location.hash.slice(1)).get("d");
  if (sent) history.replaceState(null, "", location.pathname);
  const payload = sent || kept();
  if (!payload) {
    return message("anton", "Hola, soy Anton", "Abre esta página con el botón que te mandé por WhatsApp.");
  }
  if (!window.DecompressionStream) {
    return message("anton-oops", "Tu teléfono no puede abrir esta página", "Actualiza tu teléfono o su navegador y vuelve a tocar el botón.");
  }
  try {
    const data = await decode(payload);
    keep(payload);
    accent(data.c);
    await open(data, history.state?.game);
  } catch {
    broken();
  }
}

addEventListener("hashchange", () => {
  if (!location.hash.startsWith("#d=")) return;
  keep(location.hash.slice(3));
  history.replaceState(null, "", location.pathname);
  location.reload();
});
addEventListener("popstate", () => { if (!location.hash) location.reload(); });
main();
