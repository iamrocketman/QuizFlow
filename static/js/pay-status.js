"use strict";
// The token stays in the part of the address that browsers never send to a server.
const token = location.hash.slice(1);
const box = document.getElementById("status");
let shown = "";

async function check() {
  let data;
  try {
    data = await api("/payments/status", { method: "POST", data: { token } });
  } catch (error) {
    if (error.status === 404 || error.status === 400) {
      box.replaceChildren(el("h1", {}, "This payment link is not valid"), el("p", {}, "Open the full link again, or send your payment details once more."), el("a", { className: "btn", href: "/pay" }, "Go to payment"));
      return;
    }
    if (!shown) box.replaceChildren(el("h1", {}, "Could not check your payment"), el("p", {}, error.message + " This page keeps trying."));
    setTimeout(check, 10000);
    return;
  }
  const key = data.status + (data.password || "");
  if (key !== shown) { shown = key; box.replaceChildren(...VIEWS[data.status](data)); }
  if (data.status === "pending") setTimeout(check, 10000);
}

const summary = (d) => el("p", { className: "muted" }, `${d.plan}, ${d.amount} BDT. Transaction ${d.trxId}.`);
const copy = (text, label) => el("button", { className: "btn plain small", "aria-label": `Copy ${label}`, onclick: async () => {
  try { await navigator.clipboard.writeText(text); toast("Copied"); } catch { toast("Could not copy. Select it and copy it yourself."); }
} }, "Copy");
const detail = (label, value) => el("div", {}, el("span", { className: "label" }, label), el("div", { className: "row between" }, el("strong", { className: "secret" }, value), copy(value, label.toLowerCase())));

const VIEWS = {
  pending: (d) => [
    el("h1", {}, "We are checking your payment"),
    el("p", {}, "Your login details will appear on this page as soon as we confirm it. You can leave it open, or bookmark it and come back."),
    summary(d),
    el("p", { className: "muted small" }, "Keep this link private. Anyone who has it can see your first password."),
  ],
  approved: (d) => (d.password ? [
    el("h1", {}, "Your account is ready"),
    detail("Email", d.email), detail("First password", d.password),
    el("p", { className: "muted" }, "You will choose your own password when you sign in. After that, this one stops working."),
    el("a", { className: "btn full", href: "/admin" }, "Sign in"),
  ] : [
    el("h1", {}, "Your plan is active"), summary(d),
    el("p", {}, "Sign in as ", el("strong", {}, d.email), " with the password you already have."),
    el("a", { className: "btn full", href: "/admin" }, "Sign in"),
  ]),
  rejected: (d) => [
    el("h1", {}, "We could not confirm your payment"), el("p", {}, d.reason), summary(d),
    el("p", {}, "Check the TrxID in your SMS, then send the details again."),
    el("a", { className: "btn full", href: `/pay?plan=${encodeURIComponent(d.plan)}` }, "Send the details again"),
  ],
};
check();
