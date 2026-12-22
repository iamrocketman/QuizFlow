"use strict";
const SAMPLE = [
  { text: "What is the reward for land as a factor of production?", options: ["Wages", "Rent", "Interest", "Profit"], correct: 1 },
  { text: "Price rises and nothing else changes. What happens to quantity demanded?", options: ["It rises", "It falls", "It stays the same", "It becomes zero"], correct: 1 },
  { text: "Which of these is capital?", options: ["A river", "A shop worker", "A sewing machine", "Farmland"], correct: 2 },
];
const box = document.getElementById("sample");
let marks = [];

const tally = () => el("span", { className: "tally", "aria-hidden": "true" },
  SAMPLE.map((_, i) => el("i", { className: marks[i] ? "right" : marks[i] === false ? "wrong" : "" })));

function draw(focus) {
  const index = marks.length;
  if (index === SAMPLE.length) return drawScore();
  const { text, options, correct } = SAMPLE[index];
  const status = el("p", { role: "status", className: "muted small" }, "Shade a bubble to answer.");
  const head = el("div", { className: "row between sample-head" }, el("span", { className: "muted small" }, `Try it: question ${index + 1} of ${SAMPLE.length}`), tally());
  const rows = options.map((option, i) => el("label", { className: "option" },
    el("input", { type: "radio", name: "sample", onchange: () => {
      marks.push(i === correct);
      rows.forEach((row, j) => {
        row.querySelector("input").disabled = true;
        if (j === correct) { row.classList.add("is-right"); row.append(el("em", {}, "Correct")); }
        else if (j === i) { row.classList.add("is-wrong"); row.append(el("em", {}, "Your answer")); }
      });
      head.lastChild.replaceWith(tally());
      status.textContent = i === correct ? "Correct." : `The answer is ${LETTERS[correct]}.`;
      next.style.visibility = "visible";
    } }), el("span", { className: "bubble" }, LETTERS[i]), el("span", {}, option)));
  const next = el("button", { className: "btn small", onclick: () => draw(true) }, marks.length === SAMPLE.length - 1 ? "See the score" : "Next question");
  next.style.visibility = "hidden";
  box.replaceChildren(el("div", { className: "stack" }, head,
    el("p", { className: "question-text" }, text),
    el("div", { className: "options", role: "radiogroup", "aria-label": text }, rows),
    el("div", { className: "row between" }, status, next)));
  if (focus) box.querySelector("input").focus({ preventScroll: true });
}

function drawScore() {
  const score = marks.filter(Boolean).length;
  const again = el("button", { className: "btn plain", onclick: () => { marks = []; draw(true); } }, "Try again");
  box.replaceChildren(el("div", { className: "stack sample-score" },
    el("p", { className: "muted small" }, "Sample quiz"),
    el("div", { className: "score" }, el("b", { className: "num" }, `${score}/${SAMPLE.length}`)), tally(),
    el("p", { role: "status" }, "Students see a sheet like this as soon as they submit, with every answer marked."), again));
  again.focus({ preventScroll: true });
}
draw(false);
