// The night as a clock. Every ray is a stretch of the night with the mask on, at its own hour. A stop
// in breathing cuts its ray short and turns it red; air that got out of the mask blows off its end.
// On opening the night goes round once, from evening to morning. Nothing moves afterwards, until a
// ray is touched. Everything drawn is in the recording; only the pace of the replay is ours.
"use strict";
(() => {
  const TAU = Math.PI * 2;
  const RED = "#ff5d43", WEAK = "#ff9b7a", AIR = "#bfe6ff";
  // The light at each hour: evening violet, deep night blue, morning yellow.
  const SKY = [[0, 104, 122, 220], [3, 92, 150, 220], [5, 130, 190, 215], [6.5, 255, 214, 120], [9, 255, 238, 190], [17, 255, 226, 170], [19, 226, 140, 140], [21, 152, 120, 210], [24, 104, 122, 220]];
  const light = (minute) => {
    const h = (((minute % 1440) + 1440) % 1440) / 60;
    const i = SKY.findIndex((s) => s[0] > h);
    const a = SKY[i - 1], b = SKY[i], k = (h - a[0]) / (b[0] - a[0]);
    return `rgb(${[1, 2, 3].map((n) => Math.round(a[n] + (b[n] - a[n]) * k)).join()})`;
  };
  const two = (n) => String(n).padStart(2, "0");
  const time = (minute) => { const m = ((Math.floor(minute) % 1440) + 1440) % 1440; return `${two(Math.floor(m / 60))}:${two(m % 60)}`; };
  const count = (n, one, many) => (n === 1 ? one : `${n} ${n % 100 === 0 || n % 100 >= 20 ? "de " : ""}${many}`);
  const spring = (x) => (x >= 1 ? 1 : 1 + 2.3 * (x - 1) ** 3 + 1.3 * (x - 1) ** 2);

  // The night in rays of `step` minutes, each with the worst that happened in it.
  function raysOf(course, step) {
    const rays = [];
    for (const [from, to] of course.parts) for (let m = from; m < to; m += step) rays.push({ at: m, end: Math.min(m + step, to), stops: [], air: 0 });
    // A recording may tell of a stop just outside the minutes the blower ran: it goes to the nearest ray.
    const off = (r, m) => (m < r.at ? r.at - m : m >= r.end ? m - r.end + 0.01 : 0);
    const find = (m) => rays.find((r) => !off(r, m)) ?? rays.filter((r) => off(r, m) < 5).sort((p, q) => off(p, m) - off(q, m))[0];
    for (const [at, kind, seconds, n] of course.stops) find(at)?.stops.push({ at, kind, seconds, n });
    for (const [at, seconds] of course.leaks) { const r = find(at); if (r) r.air = Math.max(r.air, seconds / 60); }
    return rays;
  }
  const spanOf = (course) => [course.parts[0]?.[0] ?? 0, course.parts.at(-1)?.[1] ?? 0];
  // Twelve hours go round once, as on any clock; a longer night takes the whole day.
  const roundOf = (course) => { const [a, b] = spanOf(course); return b - a > 720 ? 1440 : 720; };

  function setUp(canvas) {
    const size = canvas.clientWidth, dpr = Math.min(devicePixelRatio || 1, 2);
    if (canvas.width !== Math.round(size * dpr)) canvas.width = canvas.height = Math.round(size * dpr);
    const ctx = canvas.getContext("2d");
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.clearRect(0, 0, size, size);
    ctx.translate(size / 2, size / 2);
    return [ctx, size / 2];
  }

  function ray(ctx, r, angle, inner, length, width, grown, isSmall) {
    const worst = r.stops.length ? Math.min(...r.stops.map((s) => s.kind)) : null;
    const reach = length * (worst === 0 ? 0.3 : worst === 1 ? 0.55 : 1) * grown;
    const c = Math.cos(angle), s = Math.sin(angle);
    ctx.strokeStyle = worst === 0 ? RED : worst === 1 ? WEAK : light(r.at);
    ctx.lineWidth = worst == null ? width : width * (isSmall ? 1.15 : 1.7);
    ctx.beginPath(); ctx.moveTo(c * inner, s * inner); ctx.lineTo(c * (inner + reach), s * (inner + reach)); ctx.stroke();
    if (worst != null && !isSmall) {
      ctx.fillStyle = ctx.strokeStyle;
      ctx.beginPath(); ctx.arc(c * (inner - length * 0.16), s * (inner - length * 0.16), Math.max(width * 1.5, length * 0.055) * grown, 0, TAU); ctx.fill();
    }
    if (r.air > 0.15) for (let k = 0; k < 3; k++) { // Air off the end of the ray, thinning out.
      const a = inner + length * (1.1 + k * 0.14), bend = angle + (k + 1) * 0.012;
      ctx.strokeStyle = AIR; ctx.globalAlpha = (0.85 - k * 0.27) * r.air * grown; ctx.lineWidth = width;
      ctx.beginPath(); ctx.moveTo(Math.cos(bend) * a, Math.sin(bend) * a); ctx.lineTo(Math.cos(bend) * (a + length * 0.09), Math.sin(bend) * (a + length * 0.08)); ctx.stroke();
      ctx.globalAlpha = 1;
    }
  }

  // A small one, still: the same drawing for the other nights.
  function small(canvas, course) {
    const [ctx, half] = setUp(canvas), round = roundOf(course), step = round / 90;
    ctx.lineCap = "round";
    ctx.strokeStyle = "#ffffff1f"; ctx.lineWidth = 1; ctx.beginPath(); ctx.arc(0, 0, half * 0.5, 0, TAU); ctx.stroke();
    for (const r of raysOf(course, step)) ray(ctx, r, (((r.at + r.end) / 2) / round) * TAU - Math.PI / 2, half * 0.5, half * 0.33, Math.max(1.2, half * 0.032), 1, true);
  }

  // The large one. `host` holds a canvas and the words in its middle.
  function open(host, course) {
    const canvas = host.querySelector("canvas"), big = host.querySelector("[data-big]"), line = host.querySelector("[data-line]"), said = host.querySelector("[data-said]");
    const rest = [big.textContent, line.textContent];
    const [first, last] = spanOf(course), round = roundOf(course);
    const still = matchMedia("(prefers-reduced-motion: reduce)");
    const angleOf = (m) => (m / round) * TAU - Math.PI / 2;
    let rays = [], width = 2, frame = 0, before = 0, clock = 0, plan = null, chosen = null, puffs = [], phase = 0, orb = 0.8, flash = 0, held = 1;

    let laid = 0;
    function lay() {
      laid = canvas.clientWidth;
      const half = laid / 2, gap = (half * 0.58 * TAU) / round;
      const step = [1, 2, 3, 4, 5, 6, 8, 10].find((n) => n * gap >= 3.1) ?? 12;
      width = Math.min(step * gap * 0.55, 3.4);
      rays = raysOf(course, step);
      host.style.setProperty("--middle", `${half * 0.98}px`);
    }

    // The replay: an even pace, with a short halt at every stop so that each one is seen.
    function planned() {
      const halts = rays.filter((r) => r.stops.length), pause = Math.min(0.2, 3 / Math.max(halts.length, 1)), speed = (last - first) / 5.5;
      let t = 0.4, m = first;
      const marks = [[0, first], [t, first]];
      for (const r of halts) { t += (r.at - m) / speed; marks.push([t, r.at]); t += pause; marks.push([t, r.at + 0.01]); m = r.at + 0.01; }
      t += (last - m) / speed; marks.push([t, last]);
      return { marks, end: t, born: new Map() };
    }
    function minuteAt(t) {
      const { marks } = plan, i = marks.findIndex((k) => k[0] >= t);
      if (i <= 0) return i === 0 ? first : last;
      const [a, b] = [marks[i - 1], marks[i]];
      return a[1] + ((b[1] - a[1]) * (t - a[0])) / (b[0] - a[0] || 1);
    }

    function paint(now, hand) {
      const [ctx, half] = setUp(canvas), inner = half * 0.58, length = half * 0.21;
      const calm = ctx.createRadialGradient(0, 0, 0, 0, 0, half * 0.5 * orb);
      const glow = light(hand ?? last);
      calm.addColorStop(0, glow.replace("rgb", "rgba").replace(")", ",.34)")); calm.addColorStop(0.72, glow.replace("rgb", "rgba").replace(")", ",.16)")); calm.addColorStop(1, glow.replace("rgb", "rgba").replace(")", ",0)"));
      ctx.fillStyle = calm; ctx.beginPath(); ctx.arc(0, 0, half * 0.5 * orb, 0, TAU); ctx.fill();
      if (flash > 0) { ctx.strokeStyle = RED; ctx.globalAlpha = flash; ctx.lineWidth = 2; ctx.beginPath(); ctx.arc(0, 0, half * 0.46, -Math.PI / 2, -Math.PI / 2 + TAU * held); ctx.stroke(); ctx.globalAlpha = 1; }
      ctx.strokeStyle = "#ffffff1c"; ctx.lineWidth = 1; ctx.beginPath(); ctx.arc(0, 0, inner - length * 0.16, 0, TAU); ctx.stroke();
      ctx.lineCap = "round";
      for (const r of rays) {
        let grown = 1;
        if (plan) {
          if (hand < r.at) continue;
          if (!plan.born.has(r)) { plan.born.set(r, now); if (r.air > 0.15) puff(r, 2); if (r.stops.some((s) => s.kind === 0)) flash = 0.9; }
          grown = Math.max(0, spring((now - plan.born.get(r)) / 0.45));
        }
        ctx.globalAlpha = 1;
        ray(ctx, r, angleOf((r.at + r.end) / 2), inner, length, width, grown);
      }
      // The hours, where a clock has them.
      ctx.fillStyle = "#b9b6c9"; ctx.font = `600 ${Math.max(11, half * 0.056)}px system-ui, sans-serif`; ctx.textAlign = "center"; ctx.textBaseline = "middle";
      const every = round === 1440 ? 180 : 60;
      if (rays.length) for (let m = Math.ceil((first - 30) / every) * every; m <= last + 30; m += every) ctx.fillText(((m / 60) % 24 + 24) % 24, Math.cos(angleOf(m)) * half * 0.95, Math.sin(angleOf(m)) * half * 0.95);
      for (const p of puffs) {
        ctx.globalAlpha = Math.max(0, 1 - p.age / p.life) * 0.8; ctx.fillStyle = AIR;
        ctx.beginPath(); ctx.arc(Math.cos(p.angle) * p.far, Math.sin(p.angle) * p.far, p.size, 0, TAU); ctx.fill();
      }
      ctx.globalAlpha = 1;
      if (hand != null) { // The moon goes round with the night.
        const a = angleOf(hand), x = Math.cos(a) * half * 0.5, y = Math.sin(a) * half * 0.5;
        ctx.fillStyle = "#ffd97a2b"; ctx.beginPath(); ctx.arc(x, y, half * 0.052, 0, TAU); ctx.fill();
        ctx.fillStyle = "#ffd97a"; ctx.beginPath(); ctx.arc(x, y, half * 0.027, 0, TAU); ctx.fill();
      }
    }
    function puff(r, n) {
      const half = canvas.clientWidth / 2;
      for (let k = 0; k < n; k++) puffs.push({ angle: angleOf(r.at) + (Math.random() - 0.3) * 0.05, far: half * 0.82, drift: (Math.random() - 0.2) * 0.12, speed: half * (0.1 + Math.random() * 0.12), size: half * (0.006 + Math.random() * 0.01), age: 0, life: 0.9 + Math.random() * 0.7 });
    }

    // What the middle does for a touched moment: breathe as often as that night, and stop as long as
    // the breath did. Where the recording doesn't tell how long, the ring only flashes.
    function act(dt) {
      const a = chosen, pace = course.breaths ? 60 / course.breaths : 0;
      a.t += dt;
      if (a.air && a.t < 2.5) puff(a.ray, Math.random() < 0.35 ? 1 : 0);
      if (a.stop && !a.stop.seconds) { flash = Math.max(0, 1 - a.t / 1.2); return a.t < 1.2; }
      if (!pace) return a.air && a.t < 2.5;
      const breath = (t) => 0.8 + 0.2 * Math.sin((t / pace) * TAU - Math.PI / 2);
      if (!a.stop) { orb = breath(a.t); return a.t < pace * 2; }
      const hold = a.stop.seconds, during = a.t - pace;
      if (during < 0) orb = breath(a.t);
      else if (during < hold) {
        orb = a.stop.kind === 0 ? 0.6 : 0.66 + 0.06 * Math.sin((during / pace) * TAU - Math.PI / 2);
        flash = 0.9; held = during / hold;
        big.textContent = `${Math.min(Math.floor(during) + 1, Math.round(hold))} s`;
      } else { flash = 0; orb = breath(during - hold); big.textContent = time(a.at); }
      return during < hold + pace;
    }

    function tick(now) {
      frame = 0;
      const dt = Math.min((now - before) / 1000, 0.05);
      before = now; clock += dt;
      let hand = chosen?.at ?? null, isGoing = false;
      if (plan) {
        hand = minuteAt(clock);
        const r = rays.findLast((x) => x.at <= hand), isHalted = r?.stops.length && hand - r.at < 0.02 && hand > r.at;
        if (!isHalted) phase += dt;
        orb += ((isHalted ? 0.62 : 0.86 + 0.14 * Math.sin(phase * 3.6)) - orb) * Math.min(1, dt * 14);
        big.textContent = time(hand);
        isGoing = clock < plan.end + 0.5;
        if (!isGoing) { plan = null; hand = null; orb = 0.9; say(...rest); }
      } else if (chosen && !still.matches) { isGoing = act(dt); if (!isGoing) orb = 0.9; }
      if (!chosen) held = 1, flash = Math.max(0, flash - dt * 3); else if (!isGoing) flash = 0;
      for (const p of puffs) { p.age += dt; p.far += p.speed * dt; p.angle += p.drift * dt; }
      puffs = puffs.filter((p) => p.age < p.life);
      paint(clock, hand);
      if (isGoing || puffs.length || flash > 0) go();
    }
    const go = () => { if (!frame) { frame = requestAnimationFrame(tick); } };
    const wake = () => { before = performance.now(); go(); };
    function say(a, b) { big.textContent = a; line.textContent = b; }

    function play() {
      chosen = null; puffs = []; flash = 0;
      if (still.matches || !rays.length) { plan = null; orb = 0.9; say(...rest); return paint(0, null); }
      plan = planned(); clock = 0; phase = 0; orb = 0.8;
      line.textContent = "";
      wake();
    }

    function wordsFor(r, stop) {
      if (stop) {
        const what = stop.kind === 0 ? "respirația s-a oprit" : "respirația a slăbit";
        if (stop.seconds) return `Aici ${what} ${count(Math.round(stop.seconds), "o secundă", "secunde")}.`;
        return `Aici ${what}${stop.n > 1 ? ` de ${count(stop.n, "", "ori")}` : ""}.`;
      }
      if (r.air > 0.15) return "Aici masca scăpa aer.";
      return course.knowsStops ? "Aici ai respirat fără opriri." : "Aici aveai masca pe față.";
    }
    function choose(r, stop) {
      plan = null; puffs = []; flash = 0; held = 1;
      const at = stop?.at ?? (r.at + r.end) / 2;
      chosen = { ray: r, at, stop, air: !stop && r.air > 0.15, t: 0 };
      say(time(at), wordsFor(r, stop));
      said.textContent = `${time(at)}. ${wordsFor(r, stop)}`;
      if (still.matches) { orb = 0.9; paint(clock, at); } else wake();
    }
    const special = () => rays.filter((r, i) => r.stops.length || (r.air > 0.15 && !(rays[i - 1]?.air > 0.15)));

    canvas.addEventListener("click", (e) => {
      const b = canvas.getBoundingClientRect(), x = e.clientX - b.left - b.width / 2, y = e.clientY - b.top - b.height / 2, far = Math.hypot(x, y) / (b.width / 2);
      if (far < 0.42 || far > 1.05) return play();
      const a = (Math.atan2(y, x) + Math.PI / 2 + TAU) % TAU;
      const off = (r) => { const d = Math.abs(((((r.at + r.end) / 2) / round) * TAU) % TAU - a); return Math.min(d, TAU - d); };
      if (!rays.length) return;
      // A finger is wider than a ray: a stop close by is what was meant.
      const near = rays.filter((r) => r.stops.length && off(r) < 0.06).sort((p, q) => off(p) - off(q))[0];
      const r = near ?? rays.reduce((p, q) => (off(q) < off(p) ? q : p));
      if (off(r) < 0.12) choose(r, r.stops[0]);
    });
    host.addEventListener("keydown", (e) => {
      const way = { ArrowRight: 1, ArrowDown: 1, ArrowLeft: -1, ArrowUp: -1 }[e.key];
      if (e.key === "Enter" || e.key === " ") { e.preventDefault(); return play(); }
      if (!way) return;
      e.preventDefault();
      const all = special(), at = chosen ? chosen.ray.at : way > 0 ? -1e9 : 1e9;
      const r = way > 0 ? all.find((x) => x.at > at) : all.findLast((x) => x.at < at);
      if (r) choose(r, r.stops[0]);
    });
    new ResizeObserver(() => {
      if (canvas.clientWidth === laid) return;
      const hand = plan ? minuteAt(clock) : 0;
      lay();
      if (plan) for (const r of rays) if (r.at <= hand) plan.born.set(r, -1);
      if (!frame) paint(clock, chosen?.at ?? null);
    }).observe(canvas);
    lay();
    play();
    return { play };
  }
  window.nightClock = { open, small };
})();
