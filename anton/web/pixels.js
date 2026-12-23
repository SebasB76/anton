import { DARK, SCALE, backdrop, mix, surround } from "./dino-scene.js?v=10";
import { el } from "./ui.js?v=10";

const FACE = "800 16px 'Google Sans Flex'", CELL = 2, SAMPLE = 6, SOLID = 110, TONES = 20;
const CREAM = "#ffe9cf";
const COATS = ["#c9b5e8", "#f0a585", "#9cc9a4", "#e8c87a", "#8fb4d6", "#e39ab4", "#b9c27a", "#d9cfc4"];

export const lettersReady = () => document.fonts.load(FACE, "¿Qué?").catch(() => {});

const sheet = (w, h) => {
  const canvas = document.createElement("canvas");
  canvas.width = w;
  canvas.height = h;
  return canvas;
};

function outlined(cells, w, h, cell, drop = 0) {
  const canvas = sheet(w + 2, h + 2 + drop), ctx = canvas.getContext("2d");
  ctx.fillStyle = DARK;
  cells.forEach(([x, y]) => ctx.fillRect(x, y, 3, 3 + drop));
  cells.forEach(([x, y, color]) => {
    ctx.fillStyle = color;
    ctx.fillRect(x + 1, y + 1, 1, 1);
  });
  canvas.className = "pixels";
  canvas.style.width = `${canvas.width * cell}px`;
  canvas.setAttribute("aria-hidden", "true");
  return canvas;
}

function line(text, color, size) {
  const font = FACE.replace("16px", `${size}px`), measure = sheet(1, 1).getContext("2d");
  measure.font = font;
  const w = Math.ceil(measure.measureText(text).width) + 2, h = Math.ceil(size * 1.3), ink = sheet(w, h).getContext("2d", { willReadFrequently: true });
  ink.font = font;
  ink.textBaseline = "alphabetic";
  ink.fillText(text, 1, Math.round(size));
  const { data } = ink.getImageData(0, 0, w, h), on = (x, y) => y >= 0 && data[(y * w + x) * 4 + 3] > SOLID;
  const light = mix(color, "#ffffff", 0.45), cells = [];
  for (let y = 0; y < h; y++) for (let x = 0; x < w; x++) if (on(x, y)) cells.push([x, y, on(x, y - 1) ? color : light]);
  return outlined(cells, w, h, CELL, 1);
}

export function lettering(tag, text, { color = CREAM, size = 16, spoken = text } = {}) {
  return el(tag, { class: "lettering" }, el("span", { class: "sr-only" }, spoken), text.split("\n").map((part) => line(part, color, size)));
}

export function sprite(rows, color, cell = 2) {
  const cells = rows.flatMap((row, y) => [...row].flatMap((dot, x) => (dot === "#" ? [[x, y, color]] : [])));
  return outlined(cells, rows[0].length, rows.length, cell);
}

export function pixelEmoji(mark, size = 24, cell = 4) {
  const big = size * SAMPLE, ink = sheet(big, big).getContext("2d", { willReadFrequently: true });
  ink.font = `${Math.round(big * 0.82)}px "Apple Color Emoji", "Noto Color Emoji", "Segoe UI Emoji", sans-serif`;
  ink.textAlign = "center";
  ink.textBaseline = "middle";
  ink.fillText(mark, big / 2, big * 0.54);
  const { data } = ink.getImageData(0, 0, big, big), cells = [];
  for (let y = 0; y < size; y++) {
    for (let x = 0; x < size; x++) {
      const sum = [0, 0, 0, 0];
      for (let j = 0; j < SAMPLE; j++) {
        for (let i = 0; i < SAMPLE; i++) {
          const at = ((y * SAMPLE + j) * big + x * SAMPLE + i) * 4, alpha = data[at + 3];
          for (let c = 0; c < 3; c++) sum[c] += data[at + c] * alpha;
          sum[3] += alpha;
        }
      }
      if (sum[3] / (SAMPLE * SAMPLE) < SOLID) continue;
      const tones = sum.slice(0, 3).map((v) => Math.min(255, Math.round(v / sum[3] / TONES) * TONES).toString(16).padStart(2, "0"));
      cells.push([x, y, mix(`#${tones.join("")}`, "#c9907f", 0.14)]);
    }
  }
  const lowest = Math.max(...cells.map(([, y]) => y), 0) + 1;
  return outlined(cells, size, lowest, cell);
}

export const coat = (name) => COATS[[...name.toLowerCase()].reduce((sum, letter) => sum + letter.codePointAt(0), 0) % COATS.length];

export function strip(colors, h = 250, distance = 0) {
  const canvas = sheet(400 * SCALE, h * SCALE), ctx = canvas.getContext("2d");
  ctx.scale(SCALE, SCALE);
  backdrop(ctx, { w: 400, h, ground: h - 38 }, distance, colors, 0);
  canvas.className = "land";
  canvas.setAttribute("aria-hidden", "true");
  return canvas;
}

export function livingScene(canvas, colorsAt) {
  const ctx = canvas.getContext("2d");
  let view = { w: 400, h: 0, ground: 0 };

  function fit() {
    const box = canvas.getBoundingClientRect(), h = Math.round((box.height / box.width) * 400);
    if (!box.width || h === view.h) return;
    view = { w: 400, h, ground: h - 38 };
    canvas.width = 400 * SCALE;
    canvas.height = h * SCALE;
  }

  function frame(now) {
    fit();
    ctx.setTransform(SCALE, 0, 0, SCALE, 0, 0);
    const colors = colorsAt(view);
    backdrop(ctx, view, 0, colors, now);
    surround(colors);
    requestAnimationFrame(frame);
  }
  requestAnimationFrame(frame);
}
