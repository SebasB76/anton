import { count, el, icon, plain, rich } from "./ui.js?v=10";

const LETTERS = "ABCDEF";
const RING = 2 * Math.PI * 42;

function verdict(right, total) {
  const part = right / total;
  if (part === 1) return "¡Todas bien!";
  if (part >= 0.7) return "¡Bien ahí!";
  return part >= 0.4 ? "Ya casi lo tienes" : "Dale otra vuelta";
}

export function quiz(questions) {
  const box = el("div", { class: "quiz" });

  function play(round, focus) {
    const answers = [];
    const steps = el("div", { class: "steps-bar", "aria-hidden": "true" }, round.map(() => el("i", {})));
    const stage = el("div", {});
    box.replaceChildren(steps, stage);

    function ask(at, moved) {
      const q = round[at], options = q.options.map(plain);
      steps.children[at].className = "now";
      const title = el("h3", { tabindex: "-1" }, el("span", { class: "d" }, `Pregunta ${at + 1} de ${round.length}`), rich(q.question));
      const said = el("div", { class: "said", role: "status" });
      const buttons = options.map((text, i) => el("button", { class: "opt", type: "button", onclick: () => answer(i) },
        el("span", { class: "letter", "aria-hidden": "true" }, LETTERS[i]), el("span", { class: "x" }, text)));

      function answer(picked) {
        const good = picked === q.answer, last = at === round.length - 1;
        answers.push(good);
        steps.children[at].className = good ? "ok" : "bad";
        buttons.forEach((button, i) => {
          button.disabled = true;
          const mark = i === q.answer ? "ok" : i === picked ? "bad" : "";
          if (!mark) return button.classList.add("off");
          button.classList.add(mark);
          button.firstChild.replaceChildren(icon(mark === "ok" ? "check" : "cross"));
        });
        const next = el("button", { class: "btn btn-accent block", type: "button", onclick: () => (last ? finish() : ask(at + 1, true)) },
          last ? "Ver mi resultado" : "Siguiente");
        said.className = `said ${good ? "ok" : "bad"}`;
        said.replaceChildren(el("b", {}, good ? "¡Esa es!" : `Era: ${options[q.answer]}`), q.why ? el("p", {}, rich(q.why)) : "");
        stage.append(next);
        next.focus({ preventScroll: true });
        next.scrollIntoView({ block: "nearest" });
      }

      stage.replaceChildren(title, ...buttons, said);
      if (moved) {
        title.focus({ preventScroll: true });
        if (box.getBoundingClientRect().top < 0) box.scrollIntoView();
      }
    }

    function finish() {
      const right = answers.filter(Boolean).length, missed = round.filter((_, i) => !answers[i]);
      const title = el("h3", { tabindex: "-1" }, verdict(right, round.length));
      const ring = document.createElementNS("http://www.w3.org/2000/svg", "svg");
      ring.setAttribute("viewBox", "0 0 100 100");
      ["rail", "fill"].forEach((name) => {
        const circle = document.createElementNS(ring.namespaceURI, "circle");
        Object.entries({ class: name, cx: 50, cy: 50, r: 42 }).forEach(([key, value]) => circle.setAttribute(key, value));
        ring.append(circle);
      });
      ring.style.setProperty("--long", RING);
      ring.style.setProperty("--left", RING * (1 - right / round.length));
      stage.replaceChildren(el("div", { class: "result" }, el("div", { class: "ring", "aria-hidden": "true" }, ring, el("b", {}, `${right}/${round.length}`)),
        title, el("p", { class: "d" }, `Acertaste ${right} de ${count(round.length, "pregunta", "preguntas")}.`)),
      missed.length ? el("div", { class: "review" }, el("h4", {}, "Para repasar"), el("ul", { class: "rows" }, missed.map((q) => el("li", {},
        el("div", { class: "x" }, el("div", {}, rich(q.question)), el("div", { class: "d good" }, plain(q.options[q.answer])), q.why ? el("div", { class: "d" }, rich(q.why)) : null))))) : "",
      missed.length && missed.length < round.length ? el("button", { class: "btn btn-accent block", type: "button", onclick: () => play(missed, true) }, "Repetir las que fallé") : "",
      el("button", { class: `btn ${missed.length && missed.length < round.length ? "btn-quiet" : "btn-accent"} block`, type: "button", onclick: () => play(questions, true) }, "Empezar de nuevo"));
      title.focus({ preventScroll: true });
      box.closest(".card").scrollIntoView({ block: "nearest" });
    }

    ask(0, focus);
  }

  play(questions, false);
  return box;
}
