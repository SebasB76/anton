import { PHASES, STAND } from "./dino-scene.js?v=11";
import { call, world } from "./game.js?v=11";
import { lettering, lettersReady, pixelEmoji, sprite, strip } from "./pixels.js?v=11";
import { el, show } from "./ui.js?v=11";

const [DUSK, NIGHT, DAWN] = PHASES, STAGE = 190;
const accent = () => getComputedStyle(document.documentElement).getPropertyValue("--accent").trim();
const STAGES = {
  dino: { colors: DAWN, line: "Salta los cactus y llega más lejos.", cast: () => [sprite(STAND, accent()), pixelEmoji("🌵", 18, 3)] },
  older: { colors: DUSK, line: "Toca lo que salió primero.", cast: () => [pixelEmoji("📼", 18, 3), pixelEmoji("📱", 18, 3)] },
  rather: { colors: { ...NIGHT, discX: 356, discY: 70 }, line: "Elige una y mira qué eligió el grupo.", cast: () => [pixelEmoji("🦅", 18, 3), pixelEmoji("👻", 18, 3)] },
};

async function leader(game, line) {
  if (game.k === "rather") return;
  const { rows } = await call(`scores/${encodeURIComponent(game.board)}`);
  if (rows.length) line.textContent = `Va primero ${rows[0].name} con ${rows[0].score}.`;
}

export async function games(d, open) {
  document.title = d.t;
  await lettersReady();
  world("", { top: DAWN.top, ground: NIGHT.ground });
  show(el("header", { class: "top" }, lettering("h1", d.t), el("span", { class: "goal" }, d.g)),
    el("div", { class: "stages" }, d.games.map((game, i) => {
      const { colors, line, cast } = STAGES[game.k], text = el("span", { class: "line" }, line);
      leader(game, text).catch(() => {});
      return el("button", { class: "stage-door", type: "button", onclick: () => open(game) }, strip(colors, STAGE, i * 900),
        lettering("span", game.t, { size: game.t.length < 8 ? 22 : 16 }), text, el("span", { class: "ground" }, cast()));
    })));
}
