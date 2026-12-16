/**
 * Silent, one-shot belly laugh. The body stays pinned to the banner;
 * the head, chest and elbows follow separate arcs.
 */
const poses = [
  // ms    tilt   x   y    smile    jaw    squint  arms
  [   0,    0,    0,   0,    0,       0,     0,      0   ],
  [ 110,    2,    4,  -3,    .07,     0,    -.14,    0   ],
  [ 240,   -4,    0,  12,    .38,     0,     .28,    .22 ],
  [ 365,   -7,    1,  21,    .65,     .06,   .92,    .75 ],
  [ 500,    5,   14,  10,    .78,     .15,   1,      .99 ],
  [ 630,   12,   25,   0,    .95,     .42,   1,      1   ],
  [ 750,   24,   31,  -3,    1,      1.09,   1,      1   ],
  [ 860,    7,   15,   8,    1,       .55,   1,      1   ],
  [ 980,   21,   27,  -1,    1,      1.00,   1,      1   ],
  [1060,   12,   22,   3,    1,       .86,   1,      1   ],
  [1180,    1,    7,  15,    .99,     .39,   1,      1   ],
  [1290,   12,   22,   3,    .98,     .84,   1,      1   ],
  [1415,    6,   13,  10,    .98,     .50,   1,      1   ],
  [1535,   23,   28,  -2,    1,      1.04,   1,      1   ],
  [1655,    7,   15,   6,    .96,     .57,   1,      1   ],
  [1785,    3,    8,  11,    .88,     .38,   1,      1   ],
  [1900,   12,   15,   6,    .90,     .68,   1,      1   ],
  [2040,    3,    8,   8,    .83,     .25,   1,      1   ],
  [2145,    0,    3,   6,    .70,     .04,   .91,    1   ],
  [2250,    0,    1,   2,    .30,     0,     .45,    1   ],
  [2350,    0,    0,   0,    0,       0,     0,      1   ],
  [2515,    0,    0,   0,    0,       0,     0,      .58 ],
  [2720,    0,    0,   0,    0,       0,     0,      0   ],
  [2860,    0,    0,   0,    0,       0,     0,      0   ],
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

const mixPoint = (a: Point, b: Point, t: number): Point =>
  [a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t];

function tangentControls(incoming: Cubic, outgoing: Cubic, strength: number): [Point, Point] {
  const [x,y] = outgoing[0], prev = incoming[2], next = outgoing[1];
  const ax = x - prev[0], ay = y - prev[1], bx = next[0] - x, by = next[1] - y;
  const a = Math.hypot(ax, ay), b = Math.hypot(bx, by);
  if (a < 1e-5 || b < 1e-5) return [prev, next];
  const tx = ax/a + bx/b, ty = ay/a + by/b, len = Math.hypot(tx,ty);
  if (len < 1e-5) return [prev,next];
  return [
    mixPoint(prev, [x - a * tx/len, y - a * ty/len], strength),
    mixPoint(next, [x + b * tx/len, y + b * ty/len], strength),
  ];
}

// Join the same landmarks with one tangent on either side of each knot.
// Blend back to the original controls before handing off to the idle SVG.
function rounded(curves: Cubic[], strength: number): Cubic[] {
  const atJoin = curves.map((curve,i) => tangentControls(curves[(i+curves.length-1)%curves.length],curve,strength));
  return curves.map(([begin,,,end],i) => [begin,atJoin[i][1],atJoin[(i+1)%curves.length][0],end]);
}

function outline(curves: Cubic[]) {
  return `M${curves[0][0]} ${curves.map(([,a,b,c])=>`C${a} ${b} ${c}`).join(" ")}Z`;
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
  const bellyMask = document.createElementNS(ns, "clipPath");
  bellyMask.id = `classcue-laugh-belly-${clipId}`;
  const bellySilhouette = document.createElementNS(ns, "path");
  bellyMask.append(bellySilhouette);
  defs.append(bellyMask);
  const farEye = svg.querySelector<SVGGElement>(".character-profile-far-eye")!.cloneNode(true) as SVGGElement;
  const puppet = document.createElementNS(ns, "g");
  puppet.setAttribute("data-laugh-puppet", "");
  layer.append(puppet);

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
  const torso = document.createElementNS(ns, "g");
  torso.setAttribute("data-laugh-torso", "");
  puppet.append(torso);
  torso.append(farEye);
  const body = path("var(--character-profile-fill)",0,torso);
  body.setAttribute("data-laugh-body", "");
  const belly = path("var(--character-belly, #f6e8c5)", 0, torso);
  belly.setAttribute("clip-path", `url(#${bellyMask.id})`);
  const clutch = document.createElementNS(ns, "g");
  torso.append(clutch);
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
  const mouth = path(ink, 2.8, torso);
  const mouthPaint = document.createElementNS(ns,"g");
  mouthPaint.setAttribute("clip-path", `url(#${lipMask.id})`);
  torso.append(mouthPaint);
  const teeth = path("var(--ui-surface)",0,mouthPaint);
  const tongue = path("#ee7e39",0,mouthPaint);
  const eye = document.createElementNS(ns, "g");
  eye.append(...Array.from(svg.querySelectorAll(".character-profile-eye, .character-profile-pupil"), p => p.cloneNode(true)));
  torso.append(eye);
  const pupils = [".character-profile-pupil", ".character-profile-far-pupil"].map(selector =>
    [svg.querySelector<SVGElement>(selector)!, layer.querySelector<SVGElement>(selector)!] as const);
  for (const node of layer.querySelectorAll("[class]")) node.removeAttribute("class");
  for (const [pupil, copy] of pupils) {
    copy.style.transform = getComputedStyle(pupil).transform;
    copy.style.transition = "transform 100ms ease-out";
  }
  const lids = path("none", 6, torso);
  const breath = path("none", 3.6, torso);
  const flecks = path("var(--ui-surface)",0,torso);
  canvas.append(layer);

  function draw(ms: number) {
    const [, angle, dx, dip, smile, jaw, shut, arms] = poseAt(ms);
    const dy = dip;
    // One climb, a planted laugh, then a separate exit. Only translation:
    // do not squeeze the pear or stretch the neck to clear the edge.
    const rise = ease((ms - 290) / 355), driftHome = ease((ms - 2345) / 450);
    const plateau = rise * (1 - driftHome);
    const leap = headroom * plateau;
    const tuck = Math.sin(Math.PI * limit((ms - 290) / 355));
    puppet.setAttribute("transform", `translate(0 ${-leap})`);
    // Rock the upper body over the planted feet. The rigid rotation carries
    // the head, chest and both arms together, not just the neck.
    torso.setAttribute("transform", `rotate(${angle * .43 * plateau} 190 365)`);
    for (const {near,thigh,toes} of legs) {
      const hip = near ? 242 : 132;
      const foot = hip + (near ? 12 : -8) * tuck;
      const low = (near ? 434 : 424) - (near ? 13 : 14) * tuck;
      thigh.setAttribute("d", `M${hip - 38} 351
        C${hip - 36} 379 ${foot - 28} ${low - 18} ${foot - 16} ${low - 4}
        Q${foot + 5} ${low + 12} ${foot + 16} ${low - 8}
        C${foot + 28} ${low - 34} ${hip + 35} 376 ${hip + 32} 349Z`);
      toes.setAttribute("transform", `translate(${foot} ${low}) rotate(${(near ? 13 : -14) * tuck})`);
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
    const round = (x: number, y: number, pearX: number, pearY: number): Point =>
      [x + (pearX - x) * plateau, y + (pearY - y) * plateau];
    const shape = ([x,y]: Point, pearX: number, pearY: number): Point => round(x,y,pearX,pearY);
    const foot = round(20 - 14 * arms, 310, 35, 310);
    const hip = round(midX, midY, 60, 225);
    const hipLow = round(47.5 - 36 * arms, 279 - 5 * arms, 25, 280);
    const hipHigh = round(63.5 - 44 * arms, 250.75 + 28 * fold, 42, 253);
    const cheekLow = round(67.5 - 19 * arms + 15 * lean, 195.25 - 34 * arms + 64 * fold, 78, 196);
    const cheekHigh = shape(pt(55.5 - 22 * arms, 168, .83), 79, 167);
    const rearNeck = shape(pt(291, 173, .71), 280, 160);
    const rearRib = shape(pt(303 + 18 * fold, 193, .57), 318, 204);
    const backHip = shape(shoulder, 336, 247);
    const rearLow = shape(pt(353, 267, .16), 350, 274);
    const rearHigh = round(369, 292, 353, 297);
    const rearFoot = round(380, 310, 343, 310);
    const nose = pt(45,76), crown = pt(164,23);
    const lowerBack = round(331,379,280,387), lowerFront = round(143,392,107,385);
    const curves = rounded([
      [foot,hipLow,hipHigh,hip], [hip,cheekLow,cheekHigh,chin],
      [chin,pt(38,125),pt(35,104),nose], [nose,pt(75,18),pt(135,16),crown],
      [crown,pt(219,27),pt(249,66),occiput],
      [occiput,rearNeck,rearRib,backHip], [backHip,rearLow,rearHigh,rearFoot],
      [rearFoot,round(393,332,337,345),round(367,365,312,373),lowerBack],
      [lowerBack,round(284,398,231,409),round(198,404,154,409),lowerFront],
      [lowerFront,round(87,384,69,367),round(47,363,42,340),foot],
    ], Math.max(plateau,ease(smile)));
    const front = curves.slice(0,2), back = curves.slice(5,7);
    const silhouette = outline(curves);
    body.setAttribute("d",silhouette);
    bellySilhouette.setAttribute("d",silhouette);
    // The belly patch stays on the torso as the wrists lower on exit.
    const bellyRise = (1-arms)*125 + fold*12;
    clutch.setAttribute("transform",`translate(0 ${bellyRise})`);
    clutch.setAttribute("opacity",String(ease(arms*2.2)));
    belly.setAttribute("d",`M64 294 C58 238 91 ${193-5*jaw} 152 ${190-5*jaw}
      C222 ${181-4*jaw} 277 235 280 288
      C286 343 249 371 178 371 C119 371 71 347 64 294Z`);
    belly.setAttribute("opacity",String(.74 * ease(arms*1.64)));
    for(const {dir,arm,palm} of hands) {
      const near=dir===1;
      const x=near?172-12*jaw+7*lean:85+6*jaw+3*lean;
      const y=near?272-21*jaw+5*fold:265-14*jaw+9*fold;
      const shoulder = 219 - 32 * jaw + (1 + 2 * jaw) * Math.sin(ms / 39) * arms;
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
    // Round the lip corners with small return arcs. The open shape closes
    // back into the same single stroke when the jaw comes to rest.
    const left = 31 + 17 * smile, right = 94 + 72 * smile;
    const ly = 143 - 16 * smile, ry = 143 - 24 * smile - 6 * jaw;
    const a: Point = [left + 4 * jaw,ly], b: Point = [right - 6 * jaw,ry];
    const c: Point = [right - 2 * jaw,ry + 14 * jaw], d: Point = [left + 2 * jaw,ly + 16 * jaw];
    const lip1: Point = [51 + 26 * smile,144 + (-9 * smile)];
    const lip2: Point = [73 + 52 * smile,144 + (-11 * smile)];
    const jawline = outline(rounded([
      [a,lip1,lip2,b],
      [b,[right+2*jaw,ry-.5*jaw],[right+3*jaw,ry+7*jaw],c],
      [c,[lip2[0]+41*jaw,lip2[1]+110*jaw],[lip1[0]-5*jaw,lip1[1]+105*jaw],d],
      [d,[left-2*jaw,ly+11*jaw],[left-3*jaw,ly+2*jaw],a],
    ],ease(jaw/.64)));
    mouth.setAttribute("transform",turn);
    mouthPaint.setAttribute("transform",turn);
    mouth.setAttribute("d",jawline);
    lipSilhouette.setAttribute("d",jawline);
    teeth.setAttribute("d",`M58 130 Q103 143 150 ${121-5*jaw}
      Q157 ${117-3*jaw} 153 ${123+6*jaw} Q112 ${147+7*jaw} 66 ${138+8*jaw}
      Q58 ${135+7*jaw} 58 130Z`);
    teeth.setAttribute("opacity",String(limit((jaw-.15)*5)));
    tongue.setAttribute("d",`M82 ${134+51*jaw} C86 ${130+19*jaw} 132 ${129+25*jaw} 143 ${126+51*jaw}
      C146 ${136+69*jaw} 115 ${137+79*jaw} 95 ${134+62*jaw}
      Q81 ${135+58*jaw} 82 ${134+51*jaw}Z`);
    tongue.setAttribute("opacity",String(limit((jaw-.34)*4)));
    // Two short ink bursts and a pair of flying tears, never a loop.
    const burst=limit((ms-(ms>1200?1430:630))/340), fade=Math.sin(burst*Math.PI);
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
  const lift = Math.min(146, Math.max(0, (original.top - viewportTop) / scale + 8));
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
  let frame = 0;
  let press: {id: number; x: number; y: number; moved: boolean} | undefined;
  const syncButton = () => button.setAttribute("aria-disabled", String(!enabled() || !!stage));
  const stop = () => {
    if (frame) cancelAnimationFrame(frame);
    frame = 0;
    stage?.remove();
    stage = undefined;
    syncButton();
  };
  const preferenceChanged = stop;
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
    if (!deliberate || !enabled() || stage) return;
    const mounted = mountLaughStage(svg, hero);
    if (!mounted) return;
    stage = mounted;
    const draw = prepare(svg, mounted.canvas, mounted.lift);
    syncButton();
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
  const noKeyRepeat = (event: KeyboardEvent) => {
    if (event.repeat && (event.key === "Enter" || event.key === " ")) event.preventDefault();
  };
  button.addEventListener("click", click);
  button.addEventListener("keydown", noKeyRepeat);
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
    button.removeEventListener("pointerdown", down);
    button.removeEventListener("click", click);
    button.removeEventListener("keydown", noKeyRepeat);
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
