// Prints the sheet and keeps what is written on it while the period changes, in this tab only.
"use strict";
for (const field of document.querySelectorAll("[data-keep]")) {
  const key = `sheet.${field.dataset.keep}`;
  field.textContent = sessionStorage.getItem(key) ?? "";
  field.addEventListener("input", () => {
    // A field emptied by hand keeps a line break, which would hide its hint and print as a blank.
    if (!field.textContent.trim()) field.textContent = "";
    sessionStorage.setItem(key, field.innerText);
  });
}
document.querySelector("[data-print]").addEventListener("click", () => print());
document.querySelector("[name=notes]")?.addEventListener("change", (e) => e.target.form.submit());
