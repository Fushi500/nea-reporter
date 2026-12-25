// The first screen: hands the nights to the clocks, and explains the figure that is touched.
"use strict";
(() => {
  const data = document.getElementById("nights");
  if (!data) return;
  const nights = JSON.parse(data.textContent);
  const dial = document.querySelector("[data-clock]");
  window.nightClock.open(dial, nights[dial.dataset.clock]);
  const rest = [...document.querySelectorAll("[data-small]")];
  const small = () => { for (const c of rest) window.nightClock.small(c, nights[c.dataset.small]); };
  small();
  let wide = innerWidth;
  addEventListener("resize", () => { if (innerWidth !== wide) { wide = innerWidth; small(); } });

  const why = document.getElementById("why"), buttons = [...document.querySelectorAll("[data-why]")];
  for (const b of buttons) b.addEventListener("click", () => {
    const isOpen = b.getAttribute("aria-expanded") === "true";
    for (const x of buttons) x.setAttribute("aria-expanded", String(x === b && !isOpen));
    why.hidden = isOpen;
    why.textContent = b.dataset.why;
  });
})();
