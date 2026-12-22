"use strict";
const SAMPLE = [
  { text: "What is the reward for land as a factor of production?", options: ["Wages", "Rent", "Interest", "Profit"], correct: 1 },
  { text: "What happens to quantity demanded when price rises, other things equal?", options: ["It rises", "It falls", "It stays the same", "It becomes zero"], correct: 1 },
  { text: "Which of these is capital?", options: ["A river", "A shop worker", "A sewing machine", "Farmland"], correct: 2 },
];

function showSample(index) {
  const { text, options, correct } = SAMPLE[index];
  const box = document.getElementById("sample");
  const status = el("p", { role: "status", className: "muted" }, "Try one: shade a bubble.");
  const rows = options.map((option, i) => {
    const input = el("input", { type: "radio", name: "sample", onchange: () => {
      rows.forEach((row, j) => {
        row.querySelector("input").disabled = true;
        if (j === correct) { row.classList.add("is-right"); row.append(el("em", {}, "Correct")); }
        else if (j === i) { row.classList.add("is-wrong"); row.append(el("em", {}, "Your answer")); }
      });
      status.textContent = i === correct ? "Correct, and already marked." : `The answer is ${LETTERS[correct]}. Already marked.`;
      next.hidden = false;
    } });
    return el("label", { className: "option" }, input, el("span", { className: "bubble" }, LETTERS[i]), el("span", {}, option));
  });
  const next = el("button", { className: "link", hidden: true, onclick: () => {
    showSample((index + 1) % SAMPLE.length);
    box.querySelector("input").focus();
  } }, "Another question");
  box.replaceChildren(el("div", { className: "stack" },
    el("p", { className: "question-text" }, text),
    el("div", { className: "options", role: "radiogroup", "aria-label": text }, rows),
    el("div", { className: "row between" }, status, next)));
}
showSample(0);
