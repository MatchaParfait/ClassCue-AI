/**
 * Silent, one-shot belly laugh. The body stays pinned to the banner;
 * the head, chest and elbows follow separate arcs. No clicks or timers.
 */
const poses = [
  // ms   tilt    x     y     smile    jaw   squint  arms
  [   0,    0,    0,    0,    0,       0,     0,      0 ],
  [ 105,    3,    7,   -5,    .06,     0,    -.18,    0 ],
  [ 200,   -4,   -3,   11,    .63,     0,     .48,    .1],
  [ 305,  -12,   -7,   38,    .95,     .12,   1,     .73],
  [ 455,   31,   71,    0,   1,        1,     1,     1  ],
  [ 540,   33,   77,    1,   1,        .98,   1,     1  ],
  [ 667,    8,   34,   28,   1,        .55,   1,     1  ],
  [ 772,   25,   65,   -1,   1,        .96,   1,     1  ],
  [ 852,   22,   58,    4,   1,        .88,   1,     1  ],
  [1025,  -22,   -7,   78,   1,        .43,   1,     1  ],
  [1120,   -9,    6,   49,   1,        .83,   1,     1  ],
  [1235,  -21,   -7,   75,   1,        .40,   1,     1  ],
  [1345,  -10,    2,   55,   1,        .69,   1,     1  ],
  [1440,  -14,   -2,   63,    .93,     .15,   1,     1  ],
  [1640,   34,   79,    2,   1,       1.06,   1,     1  ],
  [1740,   32,   73,    1,   1,        .98,   1,     1  ],
  [1850,   13,   37,   20,   1,        .63,   1,     1  ],
  [1965,   24,   64,    0,   1,        .90,   1,     1  ],
  [2070,    6,   23,   23,    .98,     .54,   1,     1  ],
  [2170,   12,   30,    8,    .95,     .66,   1,     .97],
  [2335,   -7,   -3,   28,    .94,     .07,   1,     .72],
  [2430,   -2,   -1,    9,    .77,     0,     .99,   .2 ],
  [2520,    1,    1,   -2,    .12,     0,    -.1,    0  ],
  [2650,    0,    0,    0,    0,       0,     0,     0  ],
];
const limit = (n: number) => Math.max(0, Math.min(1, n));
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
  const path = (fill: string, stroke=0, parent=layer, color="var(--character-ink)") => {
    const p = document.createElementNS(ns, "path");
    p.setAttribute("fill", fill);
    if (stroke) {
      p.setAttribute("stroke", color);
      p.setAttribute("stroke-width", String(stroke));
      p.setAttribute("stroke-linecap", "round");
      p.setAttribute("stroke-linejoin", "round");
    }
    parent.append(p);
    return p;
  };
  const ink = "var(--character-ink)";
  const farEye = svg.querySelector<SVGGElement>(".character-profile-far-eye")!.cloneNode(true) as SVGGElement;
  layer.append(farEye);
  const body = path("var(--character-profile-fill)");
  const clutch = document.createElementNS(ns,"g");
  layer.append(clutch);
  const belly = path("var(--character-belly, #f6e8c5)",0,clutch);
  const hands = [-1, 1].map(dir => {
    const arm = path("var(--character-profile-fill)", 3, clutch, "#ce8a19");
    const palm = document.createElementNS(ns, "g");
    clutch.append(palm);
    const paw = "#493412";
    // The thumb and three fingertips land a beat later than the torso.
    path(paw,0,palm).setAttribute("d","M-13 -15 Q10 -23 21 -13 Q28 -4 19 15 Q5 23 -13 12 Q-21 1 -13 -15Z");
    path("none",10,palm,paw).setAttribute("d","M-4 -8 Q-18 -15 -18 -23 M-5 -5 Q-21 -3 -29 -12 M-3 4 Q-20 7 -32 -1 M-5 12 Q-19 16 -27 9");
    return {dir,arm,palm};
  });
  const mouth = path(ink, 2.8);
  const teeth = path("var(--ui-surface)");
  const tongue = path("#ee7e39");
  const eye = document.createElementNS(ns, "g");
  eye.append(...Array.from(svg.querySelectorAll(".character-profile-eye, .character-profile-pupil"), p => p.cloneNode(true)));
  layer.append(eye);
  const pupils = [".character-profile-pupil", ".character-profile-far-pupil"].map(selector =>
    [svg.querySelector<SVGElement>(selector)!, layer.querySelector<SVGElement>(selector)!] as const);
  for (const node of layer.querySelectorAll("[class]")) node.removeAttribute("class");
  const lids = path("none", 6);
  const breath = path("none", 3.6);
  const flecks = path("var(--ui-surface)");
  const original = Array.from(svg.children, e => [e, e.getAttribute("visibility")] as const);
  for (const [e] of original) e.setAttribute("visibility", "hidden");
  svg.append(layer);

  function draw(ms: number) {
    const [, angle, dx, dy, smile, jaw, shut, arms] = poseAt(ms);
    const r = angle * Math.PI / 180;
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
    const fold = limit((dy-10)/64), lean = limit(angle/33);
    const midX = 65.5 - 27*arms + 7*lean, midY = 223 - 26*arms + 53*fold;
    body.setAttribute("d",`M${20-14*arms} 310 C${47.5-36*arms} ${279-5*arms} ${63.5-44*arms} ${250.75+28*fold} ${midX} ${midY}
      C${67.5-19*arms+15*lean} ${195.25-34*arms+64*fold} ${pt(55.5-22*arms,168,.83)} ${pt(27,139)}
      C${pt(38,125)} ${pt(35,104)} ${pt(45,76)}
      C${pt(75,18)} ${pt(135,16)} ${pt(164,23)}
      C${pt(219,27)} ${pt(249,66)} ${pt(271,122)}
      C${pt(291,173,.71)} ${pt(303+18*fold,193,.57)} ${pt(327,228,.37)}
      C${pt(353,267,.16)} 369 292 380 310Z`);
    // Hands rise from below the frame as the belly rounds out.
    const rise=(1-arms)*190+fold*38;
    clutch.setAttribute("transform",`translate(0 ${rise})`);
    clutch.setAttribute("opacity",String(limit(arms*3)));
    belly.setAttribute("d",`M34 320 C28 228 66 ${176-11*jaw} ${136+12*lean} ${174-11*jaw}
      C231 ${168-12*jaw} 274 246 268 320Z`);
    belly.setAttribute("opacity",".73");
    belly.setAttribute("transform",`translate(0 ${31-14*fold})`);
    for(const {dir,arm,palm} of hands) {
      const near=dir===1;
      const x=near?172-12*jaw+7*lean:85+6*jaw+3*lean;
      const y=near?272-21*jaw+5*fold:265-14*jaw+9*fold;
      const shoulder=219-32*jaw+6*Math.sin(ms/36)*arms;
      const elbow=267-21*jaw;
      const d=near?
        `M${252+11*lean} ${shoulder-38} C308 ${shoulder-44} 340 ${elbow-42} 291 ${elbow}
         Q255 ${elbow+25} ${x+3} ${y+16} L${x+6} ${y-21} Q249 ${elbow-27} 242 ${shoulder-10}`:
        `M${52+4*lean} ${shoulder-7} C-5 ${shoulder+14} -1 ${elbow+20} ${x-5} ${y+14}
         L${x-3} ${y-17} Q35 ${elbow-14} 57 ${shoulder+14}`;
      arm.setAttribute("d",d);
      palm.setAttribute("transform",`translate(${x} ${y}) scale(${dir} 1) rotate(${near?-6-9*jaw:6-10*jaw})`);
    }
    const squash = Math.max(.01, 1 - shut), blink = shut < .77 ? 1 : 0;
    eye.setAttribute("transform",`${turn} translate(117 82) scale(1 ${squash}) translate(-117 -82)`);
    eye.setAttribute("opacity",String(blink));
    farEye.setAttribute("transform",`${turn} translate(39 95) scale(1 ${squash}) rotate(15) translate(-39 -95)`);
    farEye.setAttribute("opacity",String(blink));
    lids.setAttribute("d",`M39 95 Q51 ${69-7*jaw} 67 89 M100 83 Q120 ${48-6*jaw} 153 78`);
    lids.setAttribute("opacity",String(1-blink));
    lids.setAttribute("transform",`${turn} translate(${13*smile} ${-3*jaw})`);
    // A straight beak opens into a broad asymmetric crescent.
    const left=31+20*smile, right=94+66*smile;
    const top=143-24*smile-6*jaw;
    const edge=`M${left} ${143-16*smile} C${51+26*smile} ${144-9*smile} ${73+52*smile} ${144-11*smile} ${right} ${top}`;
    for (const p of [mouth,teeth,tongue]) p.setAttribute("transform",turn);
    mouth.setAttribute("d",edge+` C${73+52*smile+40*jaw} ${144-11*smile+104*jaw} ${51+26*smile-9*jaw} ${144-9*smile+103*jaw} ${left} ${143-16*smile}Z`);
    teeth.setAttribute("d",`M58 130 Q105 142 153 ${122-6*jaw} L150 ${122+5*jaw} Q104 ${142+14*jaw} 63 ${130+9*jaw}Z`);
    teeth.setAttribute("opacity",String(limit((jaw-.15)*5)));
    tongue.setAttribute("d",`M85 ${134+52*jaw} Q109 ${134+18*jaw} 141 ${126+44*jaw} Q122 ${138+85*jaw} 85 ${134+52*jaw}Z`);
    tongue.setAttribute("opacity",String(limit((jaw-.34)*4)));
    // Two short ink bursts and a pair of flying tears, never a loop.
    const burst=limit((ms-(ms>1200?1500:342))/340), fade=Math.sin(burst*Math.PI);
    breath.setAttribute("d","M22 37 l22 17 M12 78 l25 1 M28 116 l20 -12");
    breath.setAttribute("transform",`translate(${31*(1-burst)} ${-8*burst})`);
    breath.setAttribute("opacity",String(fade*.93));
    flecks.setAttribute("d","M-4 0 Q-21 -18 -10 -20 Q-3 -24 -4 0 M10 -8 Q10 -31 19 -27 Q27 -22 10 -8");
    flecks.setAttribute("transform",`translate(${226+50*burst} ${89-64*burst+13*burst*burst}) rotate(${30+40*burst})`);
    flecks.setAttribute("opacity",String(fade));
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
