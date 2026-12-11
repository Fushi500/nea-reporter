import { memo } from "react";

// A fixed seed keeps the night sky and the pine silhouettes still across renders.
function randomSeries(seed: number) {
  let n = seed;
  return () => {
    n = (n * 16807) % 2147483647;
    return n / 2147483647;
  };
}

function Ridge({ y, amplitude, tree, color, seed }: {
  y: number; amplitude: number; tree: number; color: string; seed: number;
}) {
  const rand = randomSeries(seed);
  let d = "M0 360";
  for (let x = 0; x < 475; x += tree * (0.18 + rand() * 0.18)) {
    const base = y + amplitude * Math.sin(x / 91 - 1.15) - Math.max(0, x - 315) * .27;
    const h = tree * (.14 + rand() * .87);
    const w = h * .18;
    const px = (value: number) => value.toFixed(1);
    d += `L${px(x - w)} ${px(base)}`;
    for (const dir of [-1, 1]) {
      for (let j = 0; j < 5; j++) {
        const f = (dir < 0 ? 5 - j : j + 1) / 5;
        const l = w * f * dir;
        const v = base - h * (1 - f);
        d += `L${px(x + l * (dir < 0 ? 1 : .45))} ${px(v - (dir > 0 ? .19 * h : 0))}`;
        d += `L${px(x + l * (dir > 0 ? 1 : .45))} ${px(v - (dir < 0 ? .19 * h : 0))}`;
      }
    }
  }
  return <path fill={color} d={d + "L490 360Z"} />;
}

export const NightSky = memo(function NightSky() {
  const rand = randomSeries(72);
  return (
    <svg viewBox="0 0 440 350" className="night-sky" preserveAspectRatio="xMaxYMid slice" aria-hidden="true">
      <defs>
        <linearGradient id="twilight" x1=".2" y1="0" x2=".35" y2=".75">
          <stop stopColor="#282763" /><stop offset=".42" stopColor="#514d9f" />
          <stop offset=".78" stopColor="#a693ed" /><stop offset=".98" stopColor="#f8b8bf" />
        </linearGradient>
        <radialGradient id="moonlight">
          <stop stopColor="#fff7df" stopOpacity=".5" /><stop offset=".45" stopColor="#dfcaff" stopOpacity=".17" />
          <stop offset="1" stopColor="#d7bbff" stopOpacity="0" />
        </radialGradient>
        <linearGradient id="shadow">
          <stop stopColor="#181a4d" stopOpacity=".96" /><stop offset=".3" stopColor="#202058" stopOpacity=".84" />
          <stop offset=".75" stopColor="#292965" stopOpacity="0" />
        </linearGradient>
        <linearGradient id="ridge" x2=".2" y2="1">
          <stop stopColor="#746fc5" /><stop offset="1" stopColor="#393683" />
        </linearGradient>
        <linearGradient id="reflection" x2="0" y2="1">
          <stop stopColor="#ba9ee7" /><stop offset="1" stopColor="#5855b0" />
        </linearGradient>
      </defs>
      <rect width="440" height="350" fill="url(#twilight)" />
      {Array.from({ length: 155 }, (_, i) => <circle key={i} cx={115 + rand() * 325} cy={rand() * 187}
        r={rand() * .95 + .2} fill="white" opacity={rand() * .8 + .15} />)}
      {[[249, 44], [386, 112], [295, 148], [202, 97], [409, 30]].map(([x, y]) =>
        <path key={x} transform={`translate(${x} ${y})`} fill="#fcf1ec" d="M0 -4.5Q.5 -.4 3.6 0Q.6 .3 0 4.5Q-.4 .3 -3.6 0Q-.5 -.4 0 -4.5Z" />)}
      <circle cx="344" cy="82" r="95" fill="url(#moonlight)" />
      <path d="M354 51A32 32 0 1 0 375 98A32 32 0 0 1 354 51" fill="#fff6d8" />
      <g fill="#e1c4f9" opacity=".34">
        <path d="M344 146q26 -7 33 -5q15 -11 31 -6q9 -5 32 -7v7Z" />
        <path d="M188 147q20 -7 33 -4q11 -11 36 -7l39 -1Z" />
      </g>
      <path d="M0 245L200 194 226 179 256 193 297 178 324 192 345 177 363 181 389 158 408 161 440 143V350H0Z" fill="#9283d3" />
      <path d="M192 228L231 207 251 202 292 167 314 184 334 190 363 209 412 183 440 170V350H0Z" fill="url(#ridge)" />
      <path d="M225 210L253 199 292 167 276 190 265 192 259 200Z M292 167L314 184 333 190 349 202 321 192 317 193 298 181Z" fill="#c6acf0" />
      <path d="M0 213L150 188 208 192 230 182 269 207 298 213 323 230 399 244 440 265V350H0Z" fill="#37357e" />
      <path d="M222 255L295 235 338 210 361 205 379 194 404 193 440 165V350H222Z" fill="#4a4496" />
      <path d="M250 264L314 245 356 231 388 204 400 206 440 182V350H250Z" fill="#313276" />
      <path d="M0 254L266 253 285 252 411 252V350H0Z" fill="url(#reflection)" />
      {Array.from({ length: 65 }, (_, i) =>
        <rect key={i} x={290 + rand() * 90} y={252 + rand() * 40} width={rand() * 31 + 1} height={rand() + .2} opacity={rand() * .55} fill="#ecd7f6" />)}
      <path d="M0 190L198 226 244 245 298 251 315 254 233 256 199 265 250 270 138 281V350H0Z" fill="#2c2d69" />
      <Ridge y={276} amplitude={10} tree={14} color="#272761" seed={7} />
      <Ridge y={298} amplitude={27} tree={32} color="#1e2052" seed={12} />
      <Ridge y={332} amplitude={34} tree={51} color="#14193f" seed={33} />
      <path fill="#131739" d="M0 350V307L150 343 302 340 402 293 440 270V350Z" />
      <rect width="440" height="350" fill="url(#shadow)" />
    </svg>
  );
});
