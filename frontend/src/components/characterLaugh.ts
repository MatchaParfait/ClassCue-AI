/**
 * One hand-drawn rig, two framings. The upper silhouette and its eyes use
 * the portrait's coordinates at an isotropic .44 ratio. Start on its exact
 * portrait projection; pull back as the feet and belly enter the banner.
 */
const portraitScale = .44;
const portraitX = 138, portraitY = 10;
const end = 2900;
const limit = (n: number) => Math.max(0, Math.min(1, n));
const ease = (n: number) => { const t = limit(n); return t*t*(3-2*t); };
const mix = (a: number, b: number, t: number) => a+(b-a)*t;
type Point = readonly [number, number];
type Cubic = readonly [Point, Point, Point, Point];
const P = (x:number,y:number): Point => [portraitX+portraitScale*x,portraitY+portraitScale*y];
const mixP = (a:Point,b:Point,t:number):Point => [mix(a[0],b[0],t),mix(a[1],b[1],t)];
const anchor = P(117,82);
const pivot = P(152,169);

const keys = [
  // ms     head  torso smile jaw   shut  embrace
  [   0,    0,     0,    0,   0,    0,    0   ],
  [ 110,    2,     0,   .1,   0,  -.12,   0   ],
  [ 245,   -4,    -2,   .32,  0,   .25,   .28 ],
  [ 355,   -6,    -2,   .55, .02,  .70,   .73 ],
  [ 510,    0,     0,   .74, .14,   1,     1  ],
  [ 650,    9,     4,   .91, .55,   1,     1  ],
  [ 750,   13,     7,    1,   1,    1,     1  ],
  [ 840,    8,     3,    1,  .52,   1,     1  ],
  [ 975,   12,     6,    1,  .94,   1,     1  ],
  [1090,    5,     2,   .95, .45,   1,     1  ],
  [1220,    9,     5,    1,  .81,   1,     1  ],
  [1345,    3,     0,   .93, .38,   1,     1  ],
  [1515,   12,     7,    1,  .96,   1,     1  ],
  [1660,    6,     3,   .95, .48,   1,     1  ],
  [1890,    9,     5,   .89, .71,   1,     1  ],
  [2045,    3,     1,   .8,  .22,  .98,    1  ],
  [2165,    1,     0,   .59, .06,  .72,    1  ],
  [2300,    0,     0,   .16,  0,   .18,    1  ],
  [2390,    0,     0,    0,   0,    0,     1  ],
  [2550,    0,     0,    0,   0,    0,     .72],
  [2810,    0,     0,    0,   0,    0,     0  ],
  [2900,    0,     0,    0,   0,    0,     0  ],
];

// Monotone tangents prevent hidden overshoot between held key poses.
const tangents = keys.map((pose,i) => pose.map((v,d) => {
  const a=keys[i-1], b=keys[i+1];
  if (!a || !b || !d) return 0;
  const l=pose[0]-a[0], r=b[0]-pose[0], m=(v-a[d])/l, n=(b[d]-v)/r;
  const w=2*r+l, z=r+2*l;
  return m*n>0 ? (w+z)/(w/m+z/n) : 0;
}));
function poseAt(ms:number) {
  if (ms<=0) return keys[0];
  if (ms>=end) return keys.at(-1)!;
  const i=keys.findIndex(p=>p[0]>=ms), a=keys[i-1], b=keys[i];
  const h=b[0]-a[0],t=(ms-a[0])/h,t2=t*t,t3=t2*t;
  return a.map((v,d)=>mix(v,b[d],3*t2-2*t3)
    + h*((t3-2*t2+t)*tangents[i-1][d]+(t3-t2)*tangents[i][d]));
}

function outline(curves:Cubic[], strength=0) {
  // Preserve landmarks; give shared knots a common tangent during acting.
  const joins=curves.map(([p,q],i):[Point,Point]=>{
    const c=curves[(i+curves.length-1)%curves.length][2];
    const a=p[0]-c[0], b=p[1]-c[1], d=q[0]-p[0], e=q[1]-p[1];
    const u=Math.hypot(a,b), v=Math.hypot(d,e);
    if(u<1e-6||v<1e-6)return [c,q];
    const x=a/u+d/v, y=b/u+e/v, len=Math.hypot(x,y);
    if(len<1e-6)return [c,q];
    return [mixP(c,[p[0]-u*x/len,p[1]-u*y/len],strength),mixP(q,[p[0]+v*x/len,p[1]+v*y/len],strength)];
  });
  return `M${curves[0][0]}${curves.map((c,i)=>`C${joins[i][1]} ${joins[(i+1)%curves.length][0]} ${c[3]}`).join("")}Z`;
}

let rigId = 0;
function prepare(source:SVGSVGElement, canvas:SVGSVGElement, headroom:number) {
  const ns="http://www.w3.org/2000/svg";
  const node = <K extends keyof SVGElementTagNameMap>(tag:K, to:SVGElement) => {
    const e=document.createElementNS(ns,tag);
    to.append(e);return e;
  };
  const set=(e:SVGElement, attrs:Record<string,string|number>)=>{
    for(const [k,v] of Object.entries(attrs)) e.setAttribute(k,String(v));
  };
  const ink="var(--character-ink)", yellow="var(--character-profile-fill)", belly="var(--character-belly, #f6e8c5)";
  const path=(to:SVGElement,d:string,fill:string,stroke?:string,width=2.5)=>{
    const e=node("path",to);set(e,{d,fill});
    if(stroke)set(e,{stroke,"stroke-width":width,"stroke-linecap":"round","stroke-linejoin":"round"});
    return e;
  };
  const stage=node("g",canvas);
  const id=++rigId;
  stage.setAttribute("data-giggle","");
  const defs=node("defs",stage);
  function makeClip(name:string) {
    const clip=node("clipPath",defs);clip.id=`cc-mascot-${name}-${id}`;
    return {mask:path(clip,"","black"),ref:`url(#${clip.id})`};
  }
  const bellyMask=makeClip("belly"), jawMask=makeClip("jaw");
  const rig=node("g",stage); rig.setAttribute("data-laugh-puppet","");
  const feet=[
    { d:"M145 298 C132 321 124 345 130 362 C133 372 146 380 148 394 L172 397 C173 382 165 364 175 350 C188 329 182 306 170 299Z",
      foot:"M147 385 C151 392 164 391 172 388 Q180 393 180 403 C184 411 175 414 165 414 C143 414 121 418 111 413 Q101 407 115 403 C124 399 143 397 147 385Z",
      toes:"M115 408 Q120 404 126 405 M127 410 Q134 405 140 405", hip:[161,320] as Point, turn:-8, yellow:"#e8a32c" },
    { d:"M217 301 C214 324 216 354 230 376 C237 387 243 400 241 414 L263 418 C271 405 269 388 276 372 C286 345 284 318 263 303Z",
      foot:"M240 404 C246 410 255 409 263 406 Q271 409 275 421 C280 431 269 437 260 437 C247 438 234 441 224 438 Q215 434 224 426 C236 418 243 412 240 404Z",
      toes:"M226 433 Q231 428 237 428 M239 434 Q245 429 251 428", hip:[250,321] as Point, turn:10, yellow:"#efad32" },
  ].map(({d,foot,toes,hip,turn,yellow:color})=>{
    const g=node("g",rig);g.setAttribute("data-laugh-foot","");
    path(g,d,color);
    path(g,foot,"#645025");
    path(g,toes,"none","#9c7735",1.6);
    return {g,hip,turn};
  });
  const chest=node("g",rig);chest.setAttribute("data-laugh-torso","");
  const farEye=node("g",chest);farEye.append(source.querySelector(".character-profile-far-eye")!.cloneNode(true));
  const silhouette=path(chest,"",yellow);silhouette.setAttribute("data-laugh-body","");
  const apron=path(chest,"M126 210C130 168 156 131 189 131C225 131 265 168 275 217C285 253 252 286 207 292C158 296 124 268 126 210Z",belly);
  apron.setAttribute("clip-path",bellyMask.ref);
  const arms=node("g",chest);
  const nearArm=path(arms,"",yellow,"#d5962b",2.45);
  const farArm=path(arms,"",yellow,"#d5962b",2.1);
  const fingers="M-14 -7C-12 -13 -7 -14 -2 -8 Q2 -14 6 -10 L10 -4 Q20 -9 23 -4 Q24 -1 16 3 Q26 1 26 6 Q24 9 17 10 Q24 10 21 15 Q16 20 8 20 C-2 20 -14 15 -16 8 Q-18 -1 -14 -7Z";
  const nearPalm=node("g",arms), farPalm=node("g",arms);
  for(const palm of [nearPalm,farPalm])path(palm,fingers,"#574323");
  const face=node("g",chest);
  const lip=path(face,"",ink,ink,2.8);
  const mouthPaint=node("g",face);mouthPaint.setAttribute("clip-path",jawMask.ref);
  const teeth=path(mouthPaint,"","var(--ui-surface)");
  const tongue=path(mouthPaint,"","#ed8144");
  const eye=node("g",face);
  eye.append(...Array.from(source.querySelectorAll(".character-profile-eye, .character-profile-pupil"),n=>n.cloneNode(true)));
  const pupils=[".character-profile-pupil",".character-profile-far-pupil"].map(sel=>[
    source.querySelector<SVGElement>(sel)!,stage.querySelector<SVGElement>(sel)!
  ] as const);
  for(const el of stage.querySelectorAll("[class]")) el.removeAttribute("class");
  for(const [p,c] of pupils){c.style.transform=getComputedStyle(p).transform;c.style.transition="transform 100ms ease-out";}
  const lids=path(face,"","none",ink,5.8);
  const laughMarks=path(chest,"M107 58l11 5 M104 76l13 1 M111 94l10 -4","none",ink,2.6);
  const tears=path(face,"M151 85q7 -13 15 -12q4 6 -15 12 M149 90q12 -4 15 0q-6 7 -15 0","var(--ui-surface)");

  return function draw(ms:number) {
    const [,head,lean,smile,jaw,shut,embrace]=poseAt(ms);
    const climb=ease((ms-240)/418);
    const home=ease((ms-2390)/458);
    const reveal=climb*(1-home);
    const zoom=mix(1/portraitScale,1,reveal);
    const hop=Math.sin(Math.PI*limit((ms-240)/418));
    const camX=mix(117,anchor[0],reveal), camY=mix(82,anchor[1],reveal)-headroom*reveal;
    // Only a uniform pull-back. The body/face are never rescaled per axis.
    rig.setAttribute("transform",`translate(${camX} ${camY}) scale(${zoom}) translate(${-anchor[0]} ${-anchor[1]})`);
    const chestLean=lean*reveal;
    chest.setAttribute("transform",`rotate(${chestLean} 206 324)`);
    for(const {g,hip,turn} of feet)g.setAttribute("transform",`translate(0 ${-8*hop}) rotate(${turn*hop} ${hip[0]} ${hip[1]})`);
    const angle=head*(.22+.78*reveal), r=angle*Math.PI/180, cs=Math.cos(r), sn=Math.sin(r);
    const t = (x:number,y:number): Point=>{
      const q=P(x,y), w=1-ease((q[1]-74)/68), u=q[0]-pivot[0],v=q[1]-pivot[1];
      return [q[0]+w*(u*(cs-1)-v*sn), q[1]+w*(u*sn+v*(cs-1))];
    };
    const bc=t(20,310), throat=t(27,139), nose=t(45,76), dome=t(164,23), back=t(271,122), bevel=t(327,228), shoulder=t(380,310);
    const hipR:Point=[298,296], bellyEnd:Point=[226,337], hipL:Point=[137,308], elbowL:Point=[112,256];
    const body=outline([
      [bc,t(75,248),t(84,197),throat],[throat,t(38,125),t(35,104),nose],
      [nose,t(75,18),t(135,16),dome],[dome,t(219,27),t(249,66),back],
      [back,t(291,173),t(303,193),bevel],[bevel,t(353,267),t(369,292),shoulder],
      [shoulder,[316,166],[309,192],[309,214]],
      [[309,214],[311,244],[317,270],hipR],
      [hipR,[282,322],[249,338],bellyEnd],
      [bellyEnd,[181,345],[151,327],hipL],
      [hipL,[126,294],[113,277],elbowL],
      [elbowL,[111,226],[115,179],bc],
    ],.9*reveal);
    set(silhouette,{d:body});set(bellyMask.mask,{d:body});
    set(apron,{opacity:.83*ease((embrace-.17)/.61)});
    set(arms,{opacity:ease((embrace-.25)/.68)});
    // Elbows follow the chest; each palm stays close to the middle of the
    // belly. Only the wrists make the small shiver of a belly laugh.
    const h = 2.4 * jaw, wr = 2.9 * Math.sin(ms/76)*jaw;
    farArm.setAttribute("d",`M164 131 C145 136 119 158 110 182
      C99 209 116 225 ${143+h} ${232+wr} L${154+h} ${216+wr}
      C135 212 126 201 131 186 Q137 168 151 162`);
    nearArm.setAttribute("d",`M274 128 C296 136 308 160 305 180
      C301 212 259 234 ${194-h} ${242+wr} L${188-h} ${223+wr}
      C225 220 251 204 263 184 Q272 165 267 154`);
    farPalm.setAttribute("transform",`translate(${151+h} ${221+wr}) rotate(24)`);
    nearPalm.setAttribute("transform",`translate(${190-h} ${230+wr}) scale(-1 1) rotate(17)`);

    const faceTransform=`rotate(${angle} ${pivot[0]} ${pivot[1]}) translate(${portraitX} ${portraitY}) scale(${portraitScale})`;
    set(face,{transform:faceTransform});set(farEye,{transform:faceTransform});
    if(ms>0&&shut<.97)for(const [p,c] of pupils)c.style.transform=p.style.transform;
    const narrow = Math.max(.027, Math.max(0,1-shut)**1.22);
    eye.setAttribute("transform",`translate(${117+7*smile} 82) scale(1 ${narrow}) translate(-117 -82)`);
    farEye.firstElementChild?.setAttribute("transform",`translate(39 95) scale(1 ${narrow}) rotate(15) translate(-39 -95)`);
    const iris=1-ease((shut-.31)/.62), closed=ease((shut-.58)/.40);
    set(eye,{opacity:iris});set(farEye,{opacity:iris});
    set(lids,{d:"M29 92Q36 83 46 91 M96 80Q112 65 133 78",opacity:closed,transform:`translate(${5*smile} 0)`});
    const L=31+23*smile,R=94+66*smile, YL=143+14*smile, YR=143+9*smile;
    const A:Point=[L+3*jaw,YL],B:Point=[R-4*jaw,YR],
      C:Point=[R-1.5*jaw,YR+14*jaw],D:Point=[L+2*jaw,YL+15*jaw];
    const U:Point=[51+28*smile,144+16*smile],V:Point=[73+43*smile,144+10*smile];
    const mouth=outline([
      [A,U,V,B],[B,[R+2*jaw,YR],[R+3*jaw,YR+7*jaw],C],
      [C,[V[0]+14*jaw,V[1]+92*jaw],[U[0]+3*jaw,U[1]+94*jaw],D],
      [D,[L-1*jaw,YL+9*jaw],[L-2*jaw,YL+2*jaw],A],
    ],ease(jaw/.51));
    set(lip,{d:mouth});set(jawMask.mask,{d:mouth});
    set(teeth,{d:`M${L+6} ${YL+3} C${U[0]} ${U[1]+1} ${V[0]} ${V[1]+1} ${R-6} ${YR+3}
      Q${R-5} ${YR+10} ${R-11} ${YR+13}
      Q${(L+R)/2} ${YL+17} ${L+9} ${YL+12} Q${L+6} ${YL+7} ${L+6} ${YL+3}Z`,opacity:ease((jaw-.17)/.61)});
    set(tongue,{d:`M${L+13} ${YL+52*jaw} C${L+19} ${YL+19*jaw} ${R-29} ${YL+28*jaw} ${R-25} ${YL+49*jaw}
      C${R-26} ${YL+72*jaw} ${L+24} ${YL+74*jaw} ${L+13} ${YL+52*jaw}Z`,opacity:.93*ease((jaw-.38)/.53)});
    const burst=ease((ms-(ms<1200?651:1420))/175)*(1-ease((ms-(ms<1200?822:1597))/168));
    set(laughMarks,{opacity:.76*burst,transform:`translate(${-9*burst} ${-4*burst})`});
    set(tears,{opacity:.85*burst});
  };
}


function mountLaughStage(source: SVGSVGElement, hero: HTMLElement) {
  const art = source.closest<HTMLElement>(".character-art");
  const original = source.getBoundingClientRect();
  if (!art || !original.width || !original.height) return;
  const scale = original.width / 400;
  const viewportTop = window.visualViewport?.offsetTop ?? 0;
  const lift = Math.min(132, Math.max(0, (original.top - viewportTop) / scale + 2));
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
