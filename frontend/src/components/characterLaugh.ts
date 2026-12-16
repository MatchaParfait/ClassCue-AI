/**
 * Silent, one-shot belly laugh. The body stays pinned to the banner;
 * the head, chest and elbows follow separate arcs.
 */
const poses = [
  // ms   tilt    x     y     smile    jaw   squint  arms
  [   0,    0,    0,    0,    0,       0,     0,      0 ],
  [ 105,    3,    7,   -5,    .06,     0,    -.18,    0 ],
  [ 200,   -4,   -3,   11,    .63,     0,     .48,    .1 ],
  [ 305,  -12,   -7,   38,    .95,     .12,   1,     .73 ],
  [ 455,   31,   71,    0,   1,        1,     1,     1 ],
  [ 540,   33,   77,    1,   1,        .98,   1,     1 ],
  [ 667,    8,   34,   28,   1,        .55,   1,     1 ],
  [ 772,   25,   65,   -1,   1,        .96,   1,     1 ],
  [ 852,   22,   58,    4,   1,        .88,   1,     1 ],
  [1025,  -22,   -7,   78,   1,        .43,   1,     1 ],
  [1120,   -9,    6,   49,   1,        .83,   1,     1 ],
  [1235,  -21,   -7,   75,   1,        .40,   1,     1 ],
  [1345,  -10,    2,   55,   1,        .69,   1,     1 ],
  [1440,  -14,   -2,   63,    .93,     .15,   1,     1 ],
  [1640,   34,   79,    2,   1,       1.06,   1,     1 ],
  [1740,   32,   73,    1,   1,        .98,   1,     1 ],
  [1850,   13,   37,   20,   1,        .63,   1,     1 ],
  [1965,   24,   64,    0,   1,        .90,   1,     1 ],
  [2070,    6,   23,   23,    .98,     .54,   1,     1 ],
  [2170,   12,   30,    8,    .95,     .66,   1,     .97 ],
  [2335,   -7,   -3,   28,    .94,     .07,   1,     .72 ],
  [2430,   -2,   -1,    9,    .77,     0,     .58,   .2 ],
  [2520,    1,    1,   -2,    .12,     0,    -.02,    0 ],
  [2650,    0,    0,    0,    0,       0,     0,     0 ],
];
const limit = (n: number) => Math.max(0, Math.min(1, n));
const ease = (n: number) => {
  const t = limit(n);
  return t * t * (3 - 2 * t);
};
const end = poses[poses.length - 1][0];

type Point = readonly [number, number];
// Shape-preserving tangents. Unlike easing each segment separately, this
// carries speed through intermediate keys without overshooting a pose.
const tangents = poses.map((pose, index) => pose.map((value, axis) => {
  const before = poses[index - 1], after = poses[index + 1];
  if (!axis || !before || !after) return 0;
  const left = pose[0] - before[0], right = after[0] - pose[0];
  const a = (value - before[axis]) / left, b = (after[axis] - value) / right;
  if (a * b <= 0) return 0;
  const w1 = 2 * right + left, w2 = right + 2 * left;
  return (w1 + w2) / (w1 / a + w2 / b);
}));

function poseAt(ms: number) {
  if (ms <= 0) return poses[0];
  if (ms >= end) return poses[poses.length - 1];
  const next = poses.findIndex(pose => pose[0] >= ms);
  const a = poses[next - 1], b = poses[next];
  const span = b[0] - a[0], t = (ms - a[0]) / span;
  const t2 = t * t, t3 = t2 * t, h = 3 * t2 - 2 * t3;
  return a.map((v, i) => v * (1 - h) + b[i] * h
    + span * ((t3 - 2 * t2 + t) * tangents[next - 1][i] + (t3 - t2) * tangents[next][i]));
}

type Cubic = readonly [Point, Point, Point, Point];
function at(curve: Cubic, axis: 0 | 1, t: number) {
  const u = 1 - t;
  return u ** 3 * curve[0][axis] + 3 * u * u * t * curve[1][axis]
    + 3 * u * t * t * curve[2][axis] + t ** 3 * curve[3][axis];
}

// The shoulder seams attach to the moving outline, not screen coordinates.
// All torso spans that can contain a shoulder are monotone in their height.
function edgeAtY(curves: Cubic[], y: number, near: boolean) {
  let edge: number | undefined;
  for (const curve of curves) {
    const a = curve[0][1], b = curve[3][1];
    if (y < Math.min(a, b) || y > Math.max(a, b)) continue;
    let lo = 0, hi = 1;
    for (let i = 0; i < 10; i++) {
      const mid = (lo + hi) / 2;
      if ((at(curve, 1, mid) < y) === (b > a)) lo = mid;
      else hi = mid;
    }
    const x = at(curve, 0, (lo + hi) / 2);
    edge = edge === undefined ? x : (near ? Math.max(edge, x) : Math.min(edge, x));
  }
  return edge;
}

let clipId = 0;

// Gaze continues on the original, occluded circles during the laugh.
// Draw directly on a temporary SVG layer, never on a global timeline.
function prepare(svg: SVGSVGElement, canvas: SVGSVGElement, headroom: number) {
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
  const defs = document.createElementNS(ns, "defs");
  layer.append(defs);
  const lipMask = document.createElementNS(ns,"clipPath");
  lipMask.id = `classcue-laugh-lip-${++clipId}`;
  const lipSilhouette = document.createElementNS(ns, "path");
  lipMask.append(lipSilhouette);
  defs.append(lipMask);
  const farEye = svg.querySelector<SVGGElement>(".character-profile-far-eye")!.cloneNode(true) as SVGGElement;
  const puppet = document.createElementNS(ns, "g");
  puppet.setAttribute("data-laugh-puppet", "");
  layer.append(puppet);
  puppet.append(farEye);
  const legs = [false, true].map(near => {
    const thigh = path(near ? "#efad30" : "#e3a02a", 0, puppet);
    const toes = document.createElementNS(ns, "g");
    toes.setAttribute("data-laugh-foot", "");
    puppet.append(toes);
    path("#493412",0,toes).setAttribute("d",
      "M-17 -12 C-22 -4 -35 -4 -44 2 C-53 8 -47 18 -33 18 L1 18 C14 18 19 11 18 4 Q17 -5 10 -12Z");
    path("none", 1.9, toes, "#a0712c").setAttribute("d", "M-33 11 q4 -5 10 -5 M-21 13 q3 -4 9 -5");
    return {near,thigh,toes};
  });
  const body = path("var(--character-profile-fill)",0,puppet);
  body.setAttribute("data-laugh-body", "");
  const clutch = document.createElementNS(ns,"g");
  puppet.append(clutch);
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
  const mouth = path(ink, 2.8, puppet);
  const mouthPaint = document.createElementNS(ns,"g");
  mouthPaint.setAttribute("clip-path", `url(#${lipMask.id})`);
  puppet.append(mouthPaint);
  const teeth = path("var(--ui-surface)",0,mouthPaint);
  const tongue = path("#ee7e39",0,mouthPaint);
  const eye = document.createElementNS(ns, "g");
  eye.append(...Array.from(svg.querySelectorAll(".character-profile-eye, .character-profile-pupil"), p => p.cloneNode(true)));
  puppet.append(eye);
  const pupils = [".character-profile-pupil", ".character-profile-far-pupil"].map(selector =>
    [svg.querySelector<SVGElement>(selector)!, layer.querySelector<SVGElement>(selector)!] as const);
  for (const node of layer.querySelectorAll("[class]")) node.removeAttribute("class");
  for (const [pupil, copy] of pupils) {
    copy.style.transform = getComputedStyle(pupil).transform;
    copy.style.transition = "transform 100ms ease-out";
  }
  const lids = path("none", 6, puppet);
  const breath = path("none", 3.6, puppet);
  const flecks = path("var(--ui-surface)",0,puppet);
  canvas.append(layer);

  function draw(ms: number) {
    const [, angle, dx, dip, smile, jaw, shut, arms] = poseAt(ms);
    const dy = dip;
    const phase = limit((ms - 430) / 788);
    // One lift-off and landing. Scale is applied to the whole character.
    const flight = Math.sin(Math.PI * phase) ** 1.37;
    const leap = headroom * flight;
    const squat = Math.sin(Math.PI * limit((ms - 245) / 185)) ** 2
      + .88 * Math.sin(Math.PI * limit((ms - 1218) / 208)) ** 2;
    const sx = 1 + .034 * squat - .044 * flight, sy = 1 - .048 * squat - .044 * flight;
    puppet.setAttribute("transform", `translate(200 ${310 - leap}) scale(${sx} ${sy}) translate(-200 -310)`);
    for (const {near,thigh,toes} of legs) {
      const hip = near ? 252 : 131;
      const foot = hip + (near ? 15 : -12) * flight;
      const low = (near ? 444 : 432) - (near ? 11 : 12) * flight;
      thigh.setAttribute("d", `M${hip - 47} 355
        C${hip - 45} 385 ${foot - 27} ${low - 16} ${foot - 16} ${low - 4}
        Q${foot + 5} ${low + 12} ${foot + 16} ${low - 8}
        C${foot + 29} ${low - 34} ${hip + 43} 379 ${hip + 36} 353Z`);
      toes.setAttribute("transform", `translate(${foot} ${low}) rotate(${(near ? 13 : -14) * flight})`);
    }
    const r = angle * Math.PI / 180, cs = Math.cos(r), sn = Math.sin(r);
    const turn = `translate(${dx} ${dy}) rotate(${angle} 150 120)`;
    // Follow the head exactly near the face, but pin the base of the body.
    const pt = (x: number, y: number, w = 1): Point => {
      const u = x - 150, v = y - 120;
      return [x + w * (dx + u * (cs - 1) - v * sn),
              y + w * (dy + u * sn + v * (cs - 1))];
    };
    if (ms > 0 && shut < .96) {
      for (const [pupil, copy] of pupils) copy.style.transform = pupil.style.transform;
    }
    const fold = limit((dip-10)/64), lean = limit(angle/33);
    const midX = 65.5 - 27*arms + 7*lean, midY = 223 - 26*arms + 53*fold;
    const chin = pt(27, 139), occiput = pt(271, 122), shoulder = pt(327, 228, .37);
    const foot: Point = [20 - 14 * arms, 310], hip: Point = [midX, midY];
    const hipLow: Point = [47.5 - 36 * arms, 279 - 5 * arms], hipHigh: Point = [63.5 - 44 * arms, 250.75 + 28 * fold];
    const cheekLow: Point = [67.5 - 19 * arms + 15 * lean, 195.25 - 34 * arms + 64 * fold];
    const cheekHigh = pt(55.5 - 22 * arms, 168, .83);
    const rearNeck = pt(291, 173, .71), rearRib = pt(303 + 18 * fold, 193, .57);
    const rearLow = pt(353, 267, .16), rearHigh: Point = [369,292], rearFoot: Point = [380,310];
    const front: Cubic[] = [[foot,hipLow,hipHigh,hip], [hip,cheekLow,cheekHigh,chin]];
    const back: Cubic[] = [[occiput,rearNeck,rearRib,shoulder],[shoulder,rearLow,rearHigh,rearFoot]];
    // The original drawing ended at y=310; the same upper silhouette now
    // continues into a pear-shaped lower belly behind the two tucked legs.
    body.setAttribute("d",`M${foot} C${hipLow} ${hipHigh} ${hip}
      C${cheekLow} ${cheekHigh} ${chin}
      C${pt(38,125)} ${pt(35,104)} ${pt(45,76)}
      C${pt(75,18)} ${pt(135,16)} ${pt(164,23)}
      C${pt(219,27)} ${pt(249,66)} ${occiput}
      C${rearNeck} ${rearRib} ${shoulder}
      C${rearLow} ${rearHigh} ${rearFoot}
      C393 332 367 365 331 379
      C284 398 198 404 143 392
      C87 384 47 363 27 346
      Q${foot[0] - 8} 328 ${foot}Z`);
    // Hands rise from below the frame as the belly rounds out.
    const bellyRise = (1-arms)*190 + fold*38;
    clutch.setAttribute("transform",`translate(0 ${bellyRise})`);
    clutch.setAttribute("opacity",String(limit(arms*3)));
    belly.setAttribute("d",`M34 279 C34 215 73 ${177-11*jaw} ${138+12*lean} ${175-11*jaw}
      C210 ${167-12*jaw} 274 214 282 276
      C285 324 252 361 164 361 C102 359 38 329 34 279Z`);
    belly.setAttribute("opacity",".73");
    belly.setAttribute("transform",`translate(0 ${31-14*fold})`);
    for(const {dir,arm,palm} of hands) {
      const near=dir===1;
      const x=near?172-12*jaw+7*lean:85+6*jaw+3*lean;
      const y=near?272-21*jaw+5*fold:265-14*jaw+9*fold;
      const shoulder = 219 - 32 * jaw + 6 * Math.sin(ms / 36) * arms;
      const elbow = 267 - 21 * jaw;
      const anchored = (preferred: number, y: number) => {
        const torsoY = y + bellyRise;
        const left = edgeAtY(front, torsoY, false);
        const right = edgeAtY(back, torsoY, true);
        return Math.min(right === undefined ? Infinity : right - 7,
          Math.max(left === undefined ? -Infinity : left + 7, preferred));
      };
      const outerY = shoulder - (near ? 38 : 7), innerY = shoulder + (near ? -10 : 14);
      const outerX = anchored(near ? 252 + 11 * lean : 52 + 4 * lean, outerY);
      const innerX = anchored(near ? 242 : 57, innerY);
      const d=near?
        `M${outerX} ${outerY} C308 ${shoulder-44} 340 ${elbow-42} 291 ${elbow}
         Q255 ${elbow+25} ${x+3} ${y+16} L${x+6} ${y-21} Q249 ${elbow-27} ${innerX} ${innerY}`:
        `M${outerX} ${outerY} C-5 ${shoulder+14} -1 ${elbow+20} ${x-5} ${y+14}
         L${x-3} ${y-17} Q35 ${elbow-14} ${innerX} ${innerY}`;
      arm.setAttribute("d",d);
      palm.setAttribute("transform",`translate(${x} ${y}) scale(${dir} 1) rotate(${near?-6-9*jaw:6-10*jaw})`);
    }
    const squash = Math.max(.025, Math.max(0, 1 - shut) ** 1.22), close = ease((shut - .45) / .50);
    const iris = 1 - ease((shut - .31) / .61), eyelid = ease((shut - .59) / .38);
    // The round eye compresses and fades into the arc without a visible
    // second pupil. The same envelope runs in reverse on reopening.
    eye.setAttribute("transform",`${turn} translate(${117+22*smile*close} ${82-7*close}) scale(1 ${squash}) translate(-117 -82)`);
    eye.setAttribute("opacity",String(iris));
    farEye.setAttribute("transform",`${turn} translate(${39+26*smile*close} ${95-12*close}) scale(1 ${squash}) rotate(15) translate(-39 -95)`);
    farEye.setAttribute("opacity",String(iris));
    lids.setAttribute("d",`M39 95 Q51 ${69-7*jaw} 67 89 M100 83 Q120 ${48-6*jaw} 153 78`);
    lids.setAttribute("opacity",String(eyelid));
    lids.setAttribute("transform",`${turn} translate(${13*smile} ${-3*jaw})`);
    // A straight beak opens into a broad asymmetric crescent.
    const left=31+20*smile, right=94+66*smile;
    const top=143-24*smile-6*jaw;
    const edge=`M${left} ${143-16*smile} C${51+26*smile} ${144-9*smile} ${73+52*smile} ${144-11*smile} ${right} ${top}`;
    mouth.setAttribute("transform",turn);
    mouthPaint.setAttribute("transform",turn);
    const jawline = edge+` C${73+52*smile+40*jaw} ${144-11*smile+104*jaw} ${51+26*smile-9*jaw} ${144-9*smile+103*jaw} ${left} ${143-16*smile}Z`;
    mouth.setAttribute("d",jawline);
    lipSilhouette.setAttribute("d",jawline);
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
  return draw;
}

/**
 * Give only the animated drawing a temporary, viewport-bounded canvas. The
 * hero and its overflow rules are unchanged. The two lower masks preserve
 * the banner/mascot crop; there is intentionally no mask at the hero's top.
 */
function mountLaughStage(source: SVGSVGElement, hero: HTMLElement) {
  const art = source.closest<HTMLElement>(".character-art");
  const original = source.getBoundingClientRect();
  if (!art || !original.width || !original.height) return;
  const scale = original.width / 400;
  const viewportTop = window.visualViewport?.offsetTop ?? 0;
  const lift = Math.min(148, Math.max(0, (original.top - viewportTop) / scale + 5));
  const top = Math.max(viewportTop, original.top - (lift + 42) * scale);
  if (original.bottom <= top) return;

  const overlay = document.createElement("div");
  overlay.className = "character-laugh-overlay";
  overlay.setAttribute("aria-hidden", "true");
  let parent = overlay;
  let left = 0;
  let offsetTop = 0;
  for (const element of [hero, art]) {
    const style = getComputedStyle(element);
    if (style.overflowX === "visible" && style.overflowY === "visible") continue;
    const rect = element.getBoundingClientRect();
    const mask = document.createElement("div");
    mask.className = "character-laugh-mask";
    Object.assign(mask.style, {
      left: `${rect.left - left}px`,
      top: `${top - offsetTop}px`,
      width: `${rect.width}px`,
      height: `${Math.max(0, rect.bottom - top)}px`,
      borderBottomLeftRadius: style.borderBottomLeftRadius,
      borderBottomRightRadius: style.borderBottomRightRadius,
    });
    parent.append(mask);
    parent = mask;
    left = rect.left;
    offsetTop = top;
  }

  const canvas = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  const height = original.bottom - top;
  canvas.classList.add("character-laugh-canvas");
  canvas.setAttribute("viewBox", `0 ${(top - original.top) / scale} 400 ${height / scale}`);
  canvas.setAttribute("preserveAspectRatio", "none");
  canvas.setAttribute("focusable", "false");
  Object.assign(canvas.style, {
    left: `${original.left - left}px`,
    top: `${top - offsetTop}px`,
    width: `${original.width}px`,
    height: `${height}px`,
  });
  const palette = getComputedStyle(source);
  for (const property of ["--character-ink", "--character-profile-fill", "--character-profile-iris",
    "--character-profile-eye-rim", "--character-belly", "--ui-surface"]) {
    canvas.style.setProperty(property, palette.getPropertyValue(property));
  }
  parent.append(canvas);
  document.body.append(overlay);
  return {
    canvas,
    lift,
    ready() { source.setAttribute("data-laugh-source", ""); },
    moved() {
      const rect = source.getBoundingClientRect();
      return [rect.x - original.x, rect.y - original.y, rect.width - original.width,
        rect.height - original.height, (window.visualViewport?.offsetTop ?? 0) - viewportTop]
        .some(delta => Math.abs(delta) > .5);
    },
    remove() {
      source.removeAttribute("data-laugh-source");
      overlay.remove();
    },
  };
}

export function installCharacterLaugh(svg: SVGSVGElement, button: HTMLButtonElement) {
  const hero = svg.closest<HTMLElement>(".library-heading");
  if (!hero || !window.matchMedia) return;
  const motion = window.matchMedia("(prefers-reduced-motion: reduce)");
  const viewport = window.visualViewport;
  const enabled = () => !motion.matches && !document.hidden
    && document.documentElement.dataset.uiTheme === "character"
    && document.documentElement.dataset.profile !== "sculpted"
    && document.documentElement.dataset.mascot !== "still"
    && !svg.closest("[hidden], [inert]");
  let stage: ReturnType<typeof mountLaughStage>;
  let frame = 0, nextTime = 0, timer = 0;
  let press: {id: number; x: number; y: number; moved: boolean} | undefined;
  const syncButton = () => button.setAttribute("aria-disabled", String(!enabled() || performance.now() < nextTime));
  const stop = () => {
    if (frame) cancelAnimationFrame(frame);
    frame = 0;
    stage?.remove();
    stage = undefined;
  };
  const preferenceChanged = () => { stop(); syncButton(); };
  const stopIfMoved = () => { if (stage?.moved()) stop(); };
  const beginsOffButton = (event: Event) => {
    if (!stage || !(event.target instanceof Element) || button.contains(event.target)) return;
    // Clicking the animated drawing above its original hit area otherwise
    // fell through as an empty-background click and cut the laugh in half.
    if (event.type === "focusin" || event.target.closest(
      "button, a, input, select, textarea, summary, [role='button'], [role='menuitem'], [role='dialog']"
    )) stop();
  };
  const move = (event: PointerEvent) => {
    if (press?.id === event.pointerId && ((event.clientX - press.x) ** 2 + (event.clientY - press.y) ** 2 > 64)) {
      press.moved = true;
    }
  };
  const cancel = () => { press = undefined; };
  const down = (event: PointerEvent) => {
    press = event.isPrimary && event.button === 0
      ? {id: event.pointerId, x: event.clientX, y: event.clientY, moved: false}
      : undefined;
  };
  const click = (event: MouseEvent) => {
    // Native button activation by keyboard or assistive tech has no pointer detail.
    const deliberate = event.detail === 0 || (press && !press.moved);
    cancel();
    const start = performance.now();
    if (!deliberate || !enabled() || start < nextTime) return;
    const mounted = mountLaughStage(svg, hero);
    if (!mounted) return;
    stage = mounted;
    const draw = prepare(svg, mounted.canvas, mounted.lift);
    nextTime = start + end + 8000;
    syncButton();
    timer = window.setTimeout(syncButton, end + 8000);
    const step = (now: number) => {
      const elapsed = now - start;
      if (elapsed >= end || !enabled()) { stop(); return; }
      draw(elapsed);
      frame = requestAnimationFrame(step);
    };
    step(start);
    mounted.ready();
  };

  button.addEventListener("pointerdown", down, {passive: true});
  button.addEventListener("click", click);
  document.addEventListener("pointermove", move, {capture: true, passive: true});
  document.addEventListener("pointerup", move, {capture: true, passive: true});
  document.addEventListener("pointercancel", cancel, true);
  document.addEventListener("pointerdown", beginsOffButton, {capture: true, passive: true});
  document.addEventListener("focusin", beginsOffButton, true);
  document.addEventListener("visibilitychange", preferenceChanged);
  window.addEventListener("scroll", stopIfMoved, {capture: true, passive: true});
  window.addEventListener("resize", stopIfMoved);
  window.addEventListener("blur", stop);
  viewport?.addEventListener("scroll", stopIfMoved, {passive: true});
  viewport?.addEventListener("resize", stopIfMoved);
  motion.addEventListener?.("change", preferenceChanged);
  const theme = new MutationObserver(preferenceChanged);
  theme.observe(document.documentElement, {
    attributes: true,
    attributeFilter: ["data-ui-theme", "data-profile", "data-mascot"],
  });
  syncButton();

  return () => {
    stop();
    theme.disconnect();
    if (timer) clearTimeout(timer);
    button.removeEventListener("pointerdown", down);
    button.removeEventListener("click", click);
    document.removeEventListener("pointermove", move, true);
    document.removeEventListener("pointerup", move, true);
    document.removeEventListener("pointercancel", cancel, true);
    document.removeEventListener("pointerdown", beginsOffButton, true);
    document.removeEventListener("focusin", beginsOffButton, true);
    document.removeEventListener("visibilitychange", preferenceChanged);
    window.removeEventListener("scroll", stopIfMoved, true);
    window.removeEventListener("resize", stopIfMoved);
    window.removeEventListener("blur", stop);
    viewport?.removeEventListener("scroll", stopIfMoved);
    viewport?.removeEventListener("resize", stopIfMoved);
    motion.removeEventListener?.("change", preferenceChanged);
  };
}
