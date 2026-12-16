/**
 * A quiet Easter egg, independent of playback / selection / pointer gaze.
 * "Pet" the back of the head in both directions. Only the decoration moves.
 */
const poses = [
  // ms    tilt°   lift   smile   jaw   squint
  [   0,    0,       0,    0,      0,     0    ],
  [ 115,   -1,      -2,    .35,    0,     .13  ],
  [ 205,   -3.5,    -6,    .65,    .05,   1    ],
  [ 395,   10,       4,    1,      1,     1    ],
  [ 465,    9,       3,    1,      .94,   1    ],
  [ 595,    1,      -7,    1,      .46,   1    ],
  [ 745,    7,       2,    1,      .85,   1    ],
  [ 880,    0,      -5,    .95,    .44,   1    ],
  [1020,    4,       1,    .95,    .67,   1    ],
  [1210,   -1,      -2,    .87,    .23,   1    ],
  [1300,    0,       0,    .78,    .03,   .9   ],
  [1380,     .7,      .5,   .6,     0,     0    ],
  [1610,    0,       0,    0,      0,     0    ],
];
const end = poses[poses.length - 1][0];

function poseAt(ms: number) {
  const next = poses.findIndex(pose => pose[0] >= ms);
  if (next <= 0) return poses[0];
  const a = poses[next - 1], b = poses[next];
  const t = (ms - a[0]) / (b[0] - a[0]);
  const ease = t * t * (3 - 2 * t);
  return a.map((v, i) => v + (b[i] - v) * ease);
}

// Gaze continues on the original, occluded circles during the laugh.
// Draw directly on a temporary SVG layer, never on a global timeline.
function prepare(svg: SVGSVGElement) {
  const ns = "http://www.w3.org/2000/svg";
  const layer = document.createElementNS(ns, "g");
  layer.setAttribute("data-giggle", "");
  layer.setAttribute("pointer-events", "none");
  const path = (fill: string, stroke?: number) => {
    const p = document.createElementNS(ns, "path");
    p.setAttribute("fill", fill);
    if (stroke) {
      p.setAttribute("stroke", "var(--character-ink)");
      p.setAttribute("stroke-width", String(stroke));
      p.setAttribute("stroke-linecap", "round");
      p.setAttribute("stroke-linejoin", "round");
    }
    layer.append(p);
    return p;
  };
  const ink = "var(--character-ink)";
  const farEye = svg.querySelector<SVGGElement>(".character-profile-far-eye")!.cloneNode(true) as SVGGElement;
  layer.append(farEye);
  const body = path("var(--character-profile-fill)");
  const mouth = path(ink, 2.8);
  const teeth = path("var(--ui-surface)");
  const tongue = path("var(--character-profile-fill)");
  const eye = document.createElementNS(ns, "g");
  eye.append(...Array.from(svg.querySelectorAll(".character-profile-eye, .character-profile-pupil"), p => p.cloneNode(true)));
  layer.append(eye);
  const pupils = [".character-profile-pupil", ".character-profile-far-pupil"].map(selector =>
    [svg.querySelector<SVGElement>(selector)!, layer.querySelector<SVGElement>(selector)!] as const);
  for (const node of layer.querySelectorAll("[class]")) node.removeAttribute("class");
  const lids = path("none", 4.8);
  const breath = path("none", 3.6);
  const original = Array.from(svg.children, e => [e, e.getAttribute("visibility")] as const);
  for (const [e] of original) e.setAttribute("visibility", "hidden");
  svg.append(layer);

  function draw(ms: number) {
    const [, angle, lift, smile, open, shut] = poseAt(ms);
    const r = angle * Math.PI / 180;
    const dx = 2.1 * angle, dy = -lift;
    const turn = `translate(${dx} ${dy}) rotate(${angle} 150 120)`;
    // Follow the head exactly near the face, but pin the base of the body.
    const pt = (x: number, y: number, w = 1) => {
      const u = x - 150, v = y - 120;
      return [x + w * (dx + u * (Math.cos(r) - 1) - v * Math.sin(r)),
              y + w * (dy + u * Math.sin(r) + v * (Math.cos(r) - 1))].join(" ");
    };
    if (shut < 1) {
      for (const [pupil, copy] of pupils) copy.style.transform = getComputedStyle(pupil).transform;
    }
    body.setAttribute("d", `M20 310C${pt(75,248,.3)} ${pt(84-13*open,197+10*open,.8)} ${pt(27,139)}
      C${pt(38,125)} ${pt(35,104)} ${pt(45,76)}
      C${pt(75,18)} ${pt(135,16)} ${pt(164,23)}
      C${pt(219,27)} ${pt(249,66)} ${pt(271,122)}
      C${pt(291,173,.78)} ${pt(303,193,.62)} ${pt(327,228,.4)}
      C${pt(353,267,.14)} 369 292 380 310Z`);
    const squash = Math.max(.01, 1 - shut);
    const blink = Math.min(1, (1 - shut) * 3);
    eye.setAttribute("transform", `${turn} translate(117 84) scale(1 ${squash}) translate(-117 -84)`);
    farEye.setAttribute("transform", `${turn} translate(39 95) scale(1 ${squash}) rotate(15) translate(-39 -95)`);
    eye.setAttribute("opacity", String(blink));
    farEye.setAttribute("opacity", String(blink));
    lids.setAttribute("d", "M28 99 Q34 88 44 96 M96 87 Q115 68 140 83");
    lids.setAttribute("opacity", String(1 - blink));
    for (const p of [mouth, teeth, tongue, lids]) p.setAttribute("transform", turn);
    const left = 31 + 7 * smile, right = 94 + 15 * smile;
    const top = 143 - 13 * smile;
    const edge = `M${left} 143 C${51+3*smile} ${144+2*smile} ${73+8*smile} ${144-2*smile} ${right} ${top}`;
    mouth.setAttribute("d", edge + ` C${73+8*smile+27*open} ${144-2*smile+58*open} ${51+3*smile+2*open} ${144+2*smile+57*open} ${left} 143Z`);
    teeth.setAttribute("d", `M45 145 Q75 148 103 134 L100 ${135+6*open} Q74 ${149+6*open} 48 ${145+6*open}Z`);
    tongue.setAttribute("d", `M60 ${143+38*open} Q73 ${143+19*open} 92 ${140+33*open} Q78 ${143+50*open} 60 ${143+38*open}Z`);
    teeth.setAttribute("opacity", String(Math.max(0, Math.min(1, (open - .17) * 5))));
    tongue.setAttribute("opacity", String(Math.max(0, Math.min(.63, (open - .38) * 2))));
    // Two short ink strokes, just for the punch line.
    const burst = Math.max(0, Math.min(1, (ms - 265) / 250));
    breath.setAttribute("d", "M7 101 l11 8 M3 135 l13 -3");
    breath.setAttribute("transform", `translate(${16*(1-burst)} ${-3*burst})`);
    breath.setAttribute("opacity", String(.78*Math.sin(burst*Math.PI)));
  }
  return {
    draw,
    remove() {
      layer.remove();
      for (const [e, value] of original) {
        if (value === null) e.removeAttribute("visibility");
        else e.setAttribute("visibility", value);
      }
    },
  };
}

export function installCharacterLaugh(svg: SVGSVGElement) {
  const hero = svg.closest<HTMLElement>(".library-heading");
  if (!hero || !window.matchMedia) return;
  const media = window.matchMedia("(hover: hover) and (pointer: fine) and (prefers-reduced-motion: no-preference)");
  const enabled = () => media.matches && !document.hidden && document.documentElement.dataset.uiTheme === "character"
    && !svg.closest("[hidden], [inert]");
  let animation: ReturnType<typeof prepare> | undefined;
  let frame = 0, nextTime = 0;
  let stroke: { start: number; peak: number; at: number } | undefined;
  const reset = () => { stroke = undefined; };
  const stop = () => {
    reset();
    if (frame) cancelAnimationFrame(frame);
    frame = 0;
    animation?.remove();
    animation = undefined;
  };
  const play = (start: number) => {
    reset();
    nextTime = start + end + 8000;
    animation = prepare(svg);
    const step = (now: number) => {
      if (now - start >= end || !enabled()) { stop(); return; }
      animation?.draw(now - start);
      frame = requestAnimationFrame(step);
    };
    step(start);
  };
  const pet = (e: PointerEvent) => {
    const now = performance.now();
    if (e.pointerType !== "mouse" || e.buttons || now < nextTime || !enabled()) return reset();
    const box = svg.getBoundingClientRect();
    if (!box.width || !box.height) return reset();
    const x = (e.clientX - box.left) * 400 / box.width;
    const y = (e.clientY - box.top) * 310 / box.height;
    if (x < 110 || x > 252 || y < 38 || y > 145) return reset();
    if (!stroke || now - stroke.at > 1150) { stroke = { start:x, peak:x, at:now }; return; }
    const dir = Math.sign(stroke.peak - stroke.start);
    if (Math.abs(stroke.peak - stroke.start) < 38 || dir * (x - stroke.peak) > 0) stroke.peak = x;
    else if (dir * (stroke.peak - x) > 33 && now - stroke.at >= 145) play(now);
  };
  hero.addEventListener("pointermove", pet, { passive: true });
  hero.addEventListener("pointerdown", reset, { passive: true });
  hero.addEventListener("pointerleave", reset);
  media.addEventListener?.("change", stop);
  window.addEventListener("blur", stop);
  document.addEventListener("visibilitychange", stop);
  return () => {
    stop();
    hero.removeEventListener("pointermove", pet);
    hero.removeEventListener("pointerdown", reset);
    hero.removeEventListener("pointerleave", reset);
    media.removeEventListener?.("change", stop);
    window.removeEventListener("blur", stop);
    document.removeEventListener("visibilitychange", stop);
  };
}
