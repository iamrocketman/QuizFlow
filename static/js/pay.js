"use strict";
const form = document.getElementById("pay");

form.addEventListener("change", (event) => {
  if (event.target.name === "plan") document.getElementById("amount").textContent = event.target.dataset.price + " BDT";
});

document.getElementById("copy").addEventListener("click", async () => {
  try {
    await navigator.clipboard.writeText(document.getElementById("number").textContent);
    toast("Number copied");
  } catch {
    toast("Could not copy. Select the number and copy it yourself.");
  }
});

/** Shrinks the screenshot so it fits the server's upload limit. */
async function shrink(file) {
  let image;
  try {
    image = await createImageBitmap(file);
  } catch {
    throw new Error("That file is not an image we can read. Use a PNG or JPG.");
  }
  const scale = Math.min(1, 1600 / Math.max(image.width, image.height));
  const canvas = el("canvas", { width: Math.round(image.width * scale), height: Math.round(image.height * scale) });
  canvas.getContext("2d").drawImage(image, 0, 0, canvas.width, canvas.height);
  return canvas.toDataURL("image/jpeg", 0.85);
}

form.addEventListener("submit", (event) => {
  event.preventDefault();
  const errorBox = form.querySelector(".error");
  const file = form.screenshot.files[0];
  if (!form.email.value.trim() || !form.trxId.value.trim() || !file) {
    errorBox.textContent = "Fill in your email address and transaction ID, and add the screenshot.";
    return;
  }
  busy(form.querySelector("button.full"), async () => {
    await api("/payments", { method: "POST", data: {
      plan: form.elements.plan.value, email: form.email.value, trxId: form.trxId.value.replace(/\s/g, ""), screenshot: await shrink(file) } });
    document.getElementById("sent-to").textContent = form.email.value.trim();
    form.hidden = true;
    const sent = document.getElementById("sent");
    sent.hidden = false;
    sent.focus();
  }, errorBox);
});
