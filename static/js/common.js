"use strict";

/** Calls the API and returns its data, or throws an Error with a readable message. */
async function api(path, { method = "GET", data, ...rest } = {}) {
  let response;
  try {
    response = await fetch("/api" + path, {
      method,
      headers: { "X-QuizFlow": "1", ...(method === "GET" ? {} : { "Content-Type": "application/json" }) },
      body: method === "GET" ? undefined : JSON.stringify(data ?? {}),
      ...rest,
    });
  } catch {
    throw Object.assign(new Error("Could not reach QuizFlow. Check your connection and try again."), { status: 0 });
  }
  const result = await response.json().catch(() => ({}));
  if (!response.ok) {
    throw Object.assign(new Error(result.message || "Something went wrong. Try again."), { status: response.status });
  }
  return result;
}

/** Builds an element. Text always goes in as text, so user content cannot inject HTML. */
function el(tag, props = {}, ...children) {
  const node = document.createElement(tag);
  for (const [key, value] of Object.entries(props || {})) {
    if (value === undefined || value === null || value === false) continue;
    if (key.startsWith("on")) node.addEventListener(key.slice(2), value);
    else if (key in node && key !== "list") node[key] = value;
    else node.setAttribute(key === "className" ? "class" : key, value === true ? "" : value);
  }
  node.append(...children.flat().filter((c) => c !== null && c !== undefined && c !== false));
  return node;
}

let toastTimer;
function toast(message) {
  const box = document.getElementById("toast");
  box.textContent = message;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => { box.textContent = ""; }, 5000);
}

/** Runs an action with its button disabled, showing any error in `errorBox` or a toast. */
async function busy(button, action, errorBox) {
  button.disabled = true;
  if (errorBox) errorBox.textContent = "";
  try {
    return await action();
  } catch (error) {
    if (errorBox) errorBox.textContent = error.message;
    else toast(error.message);
  } finally {
    button.disabled = false;
  }
}

/** Opens a dialog. `build(close)` returns its content; resolves with whatever close() is given. */
function dialog(title, build) {
  return new Promise((resolve) => {
    const box = el("dialog", { className: "stack" });
    // Settle here rather than in the close event, which background tabs delay.
    const close = (value) => { box.close(); box.remove(); resolve(value); };
    box.setAttribute("aria-label", title);
    box.append(el("h2", {}, title), ...build(close));
    box.addEventListener("close", () => close());  // Escape key
    document.body.append(box);
    box.showModal();
  });
}

function confirmDialog(title, text, action, danger = false) {
  return dialog(title, (close) => [
    el("p", {}, text),
    el("div", { className: "row" },
      el("button", { className: "btn" + (danger ? " danger" : ""), onclick: () => close(true) }, action),
      el("button", { className: "btn plain", onclick: () => close(false) }, "Cancel")),
  ]);
}

const LETTERS = "ABCD";
const formatDate = (iso, time = false) => iso
  ? new Date(iso).toLocaleString("en-GB", { day: "numeric", month: "short", year: "numeric", ...(time ? { hour: "2-digit", minute: "2-digit" } : {}) })
  : "";
const plural = (n, word) => `${n} ${word}${n === 1 ? "" : "s"}`;
