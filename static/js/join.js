"use strict";
const form = document.getElementById("join");
form.code.value = new URLSearchParams(location.search).get("code") || "";
(form.code.value ? form.elements.name : form.code).focus();

form.addEventListener("submit", (event) => {
  event.preventDefault();
  const errorBox = form.querySelector(".error");
  const empty = [...form.elements].find((field) => field.required && !field.value.trim());
  if (empty) {
    errorBox.textContent = "Fill in your code, name and email address.";
    empty.focus();
    return;
  }
  busy(form.querySelector("button"), async () => {
    await api("/join", { method: "POST", data: {
      code: form.code.value, name: form.elements.name.value, email: form.email.value } });
    location.href = "/quiz";
  }, errorBox);
});
