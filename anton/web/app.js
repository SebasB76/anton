import { config } from "./config.js?v=10";
import { dino } from "./dino.js?v=10";
import { games } from "./games.js?v=10";
import { older } from "./older.js?v=10";
import { page } from "./page.js?v=10";
import { rather } from "./rather.js?v=10";
import { accent, keep, kept, message } from "./ui.js?v=10";

const SCREENS = { config, dino, games, older, page, rather };

function open(data, game) {
  const shown = game ? { ...data, ...game } : data;
  (SCREENS[shown.k] || page)(shown, (chosen) => {
    history.pushState({ game: chosen }, "", location.pathname);
    open(data, chosen);
  });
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
    open(data, history.state?.game);
  } catch {
    message("anton-oops", "No pude abrir esta página", "Pídemela otra vez por WhatsApp.");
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
