"use strict";
const root = document.getElementById("quiz");
let paper, answers, current, endsAt, ticker, saveTimer, dirty = false, submitting = false, finished = false;

async function load() {
  try {
    const data = await api("/quiz");
    if (data.state === "done") showResult(data.result);
    else if (data.state === "running") begin(data);
    else showReady(data);
  } catch (error) {
    if (error.status === 401) { location.replace("/join"); return; }
    showProblem(error.message);
  }
}

function showProblem(message) {
  root.replaceChildren(el("div", { className: "wrap narrow band stack" },
    el("h1", {}, "The quiz did not load"), el("p", {}, message),
    el("div", { className: "row" }, el("button", { className: "btn", onclick: load }, "Try again"), el("a", { href: "/join" }, "Enter a different code"))));
}

function showReady({ quiz, student }) {
  const error = el("p", { className: "error", role: "alert" });
  root.replaceChildren(el("div", { className: "wrap narrow band" }, el("div", { className: "sheet timing stack" },
    el("h1", {}, quiz.title),
    quiz.description && el("p", {}, quiz.description),
    el("p", {}, el("strong", {}, `${plural(quiz.questionCount, "question")}, ${plural(quiz.minutes, "minute")}.`), ` You need ${quiz.passMark}% to pass.`),
    el("p", { className: "muted" }, `You are taking this as ${student}. Once you start, the clock keeps running even if you close the page. You can submit once.`),
    error,
    el("button", { className: "btn full", onclick: (e) => busy(e.target, async () => begin(await api("/quiz/start", { method: "POST" })), error) }, "Start the quiz"))));
}

function begin(data) {
  paper = data.questions;
  answers = { ...data.answers };
  endsAt = performance.now() + data.secondsLeft * 1000;
  const clock = el("span", { className: "clock", id: "clock", role: "timer" });
  root.replaceChildren(
    el("header", { className: "quiz-bar" }, el("div", { className: "wrap" }, el("strong", {}, data.quiz.title), clock)),
    el("div", { className: "wrap quiz-grid" },
      el("section", { className: "sheet", id: "question", tabIndex: -1 }),
      el("aside", { className: "sheet timing stack" },
        el("h2", { className: "small" }, "Answer sheet"),
        el("div", { className: "map", id: "map" }),
        el("p", { className: "small muted", id: "progress" }),
        el("p", { className: "small muted", id: "saved", role: "status" }),
        el("button", { className: "btn full", id: "submit", onclick: askSubmit }, "Submit quiz"))));
  const first = paper.findIndex((q) => !isAnswered(q));
  showQuestion(first < 0 ? 0 : first, false);
  tick();
  ticker = setInterval(tick, 500);
}

const isAnswered = (q) => typeof answers[q.id] === "number" || (typeof answers[q.id] === "string" && answers[q.id].trim() !== "");

function tick() {
  const left = Math.max(0, Math.ceil((endsAt - performance.now()) / 1000));
  const clock = document.getElementById("clock");
  clock.textContent = `${Math.floor(left / 60)}:${String(left % 60).padStart(2, "0")}`;
  clock.classList.toggle("low", left <= 60);
  if (left === 0) submit(true);
}

function showQuestion(index, focus = true) {
  current = index;
  const q = paper[index];
  const box = document.getElementById("question");
  let input;
  if (q.type === "written") {
    const count = el("small", { className: "hint" });
    const update = () => {
      const words = answers[q.id]?.trim() ? answers[q.id].trim().split(/\s+/).length : 0;
      count.textContent = q.maxWords ? `${words} of about ${q.maxWords} words` : plural(words, "word");
    };
    input = el("div", {}, el("textarea", { rows: 9, maxLength: 10000, value: answers[q.id] || "", "aria-labelledby": "qtext",
      oninput: (e) => { answers[q.id] = e.target.value; update(); changed(); } }), count);
    update();
  } else {
    input = el("div", { className: "options", role: "radiogroup", "aria-labelledby": "qtext" }, q.options.map((option, i) =>
      el("label", { className: "option" },
        el("input", { type: "radio", name: "answer", checked: answers[q.id] === i, onchange: () => { answers[q.id] = i; changed(); } }),
        el("span", { className: "bubble" }, LETTERS[i]), el("span", {}, option))));
  }
  const last = index === paper.length - 1;
  box.replaceChildren(el("div", { className: "stack" },
    el("p", { className: "muted" }, `Question ${index + 1} of ${paper.length}`),
    el("h1", { className: "question-text", id: "qtext" }, q.text),
    input,
    el("div", { className: "row between" },
      el("button", { className: "btn plain", disabled: index === 0, onclick: () => showQuestion(index - 1) }, "Previous"),
      last ? el("button", { className: "btn", onclick: askSubmit }, "Submit quiz")
        : el("button", { className: "btn", onclick: () => showQuestion(index + 1) }, "Next"))));
  if (focus) box.focus({ preventScroll: true });
  if (focus && box.getBoundingClientRect().top < 0) window.scrollTo(0, 0);
  drawMap();
}

function drawMap() {
  document.getElementById("map").replaceChildren(...paper.map((q, i) => el("button", {
    className: "bubble" + (isAnswered(q) ? " done" : ""), "aria-current": i === current ? "true" : null,
    "aria-label": `Question ${i + 1}, ${isAnswered(q) ? "answered" : "not answered"}`, onclick: () => showQuestion(i) }, String(i + 1))));
  document.getElementById("progress").textContent = `${paper.filter(isAnswered).length} of ${paper.length} answered`;
}

function changed() {
  dirty = true;
  drawMap();
  clearTimeout(saveTimer);
  saveTimer = setTimeout(save, 700);
}

async function save() {
  if (!dirty || submitting || finished) return;
  dirty = false;
  const status = document.getElementById("saved");
  try {
    const { secondsLeft } = await api("/quiz/answers", { method: "PUT", data: { answers } });
    endsAt = performance.now() + secondsLeft * 1000;
    if (status) status.textContent = "Answers saved";
  } catch (error) {
    dirty = true;
    if (error.status === 409 || error.status === 401) { if (!submitting) load(); return; }
    if (status) status.textContent = "Not saved. Still trying, so keep this page open.";
    clearTimeout(saveTimer);
    saveTimer = setTimeout(save, 4000);
  }
}

async function askSubmit() {
  const blank = paper.filter((q) => !isAnswered(q)).length;
  const sure = await confirmDialog("Submit your quiz?",
    blank ? `${plural(blank, "question")} still blank. You cannot change anything after you submit.` : "Every question is answered. You cannot change anything after you submit.", "Submit quiz");
  if (sure) submit(false);
}

async function submit(timeUp) {
  if (submitting || finished) return;
  submitting = true;
  clearInterval(ticker);
  clearTimeout(saveTimer);
  document.querySelector("dialog")?.dispatchEvent(new Event("close"));
  document.querySelectorAll("#quiz button, #quiz input, #quiz textarea").forEach((node) => { node.disabled = true; });
  for (let tries = 0; ; tries++) {
    try {
      const { result } = await api("/quiz/submit", { method: "POST", data: { answers } });
      showResult(result);
      if (timeUp) toast("Time is up. Your answers were submitted.");
      return;
    } catch (error) {
      if (error.status === 401 || error.status === 409 || error.status === 403) { submitting = false; load(); return; }
      document.getElementById("saved").textContent = "Could not submit yet. Trying again, so keep this page open.";
      await new Promise((r) => setTimeout(r, Math.min(3000 + tries * 1000, 10000)));
    }
  }
}

function showResult(r) {
  finished = true;
  clearInterval(ticker);
  const verdict = r.pending ? `${plural(r.pending, "written answer")} still to be marked, so this may go up.`
    : r.percentage >= r.passMark ? `Passed. The pass mark is ${r.passMark}%.` : `Not passed. The pass mark is ${r.passMark}%.`;
  const kind = (d) => (d.correct === null ? "wait" : d.correct ? "right" : "wrong");
  const label = { wait: "Waiting to be marked", right: "Correct", wrong: "Incorrect" };
  root.replaceChildren(el("div", { className: "wrap band result" }, el("article", { className: "sheet timing stack-lg" },
    el("header", { className: "stack" },
      el("h1", {}, r.quizTitle),
      el("p", { className: "muted" }, `${r.student}, ${formatDate(r.submittedAt, true)}. Reference ${r.reference}`),
      el("div", { className: "score" }, el("b", { className: "num" }, `${r.score}/${r.total}`), el("span", {}, el("strong", {}, `${r.percentage}%`), el("br"), verdict)),
      el("div", { className: "tally", "aria-hidden": "true" }, r.details.map((d) => el("i", { className: kind(d) }))),
      el("div", { className: "row no-print" }, el("button", { className: "btn", onclick: () => window.print() }, "Print or save as PDF"), el("a", { href: "/join" }, "Join another quiz"))),
    el("ol", { className: "marked" }, r.details.map((d, i) => el("li", { className: "stack" },
      el("p", {}, el("strong", {}, `${i + 1}. ${d.question}`)),
      el("p", {}, el("span", { className: "tag " + kind(d) }, d.answered ? label[kind(d)] : "Not answered"), d.answered ? `: ${d.yours}` : ""),
      d.answer && d.correct !== true && el("p", { className: "muted" }, `${d.type === "written" ? "Sample answer" : "Correct answer"}: ${d.answer}`)))))));
  window.scrollTo(0, 0);
}

window.addEventListener("beforeunload", (event) => {
  if (!dirty || finished) return;
  api("/quiz/answers", { method: "PUT", data: { answers }, keepalive: true }).catch(() => {});
  event.preventDefault();
});
load();
