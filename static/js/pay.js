"use strict";
const form = document.getElementById("pay");

function refresh() {
  const wallet = form.querySelector("[name=method]:checked");
  document.getElementById("amount").textContent = form.querySelector("[name=plan]:checked").dataset.price + " BDT";
  document.getElementById("number").textContent = wallet.dataset.number;
  document.querySelectorAll("[data-wallet]").forEach((node) => { node.textContent = wallet.dataset.name; });
}
if (form.querySelector("[name=method]")) {
  form.addEventListener("change", refresh);
  refresh(); // a reload can restore an earlier choice
  document.getElementById("copy").addEventListener("click", async () => {
    try {
      await navigator.clipboard.writeText(document.getElementById("number").textContent);
      toast("Number copied");
    } catch {
      toast("Could not copy. Select the number and copy it yourself.");
    }
  });
}

form.addEventListener("submit", (event) => {
  event.preventDefault();
  const errorBox = form.querySelector(".error");
  const empty = ["email", "sender", "trxId"].map((name) => form.elements[name]).find((field) => !field.value.trim());
  if (empty) {
    errorBox.textContent = "Fill in your email address, the number you sent from and the TrxID.";
    empty.focus();
    return;
  }
  busy(form.querySelector("button.full"), async () => {
    const { token } = await api("/payments", { method: "POST", data: {
      plan: form.elements.plan.value, method: form.elements.method.value, email: form.email.value,
      sender: form.sender.value, trxId: form.trxId.value } });
    location.href = "/pay/status#" + token;
  }, errorBox);
});
