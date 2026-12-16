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
  [1090,    5,     2,   .95, .68,   .08,   1  ],
  [1220,    9,     5,    1,  .81,   1,     1  ],
  [1345,    3,     0,   .93, .38,   1,     1  ],
  [1515,   13,     7,    1, 1.05,   1,     1  ],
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

// View keys are separate from the laugh (turn, plant, rock, return).
// 0 is the original left profile; 1 faces almost straight toward us.
const views = [
  [0, 0, 0, 0], [205,.02,0,0], [327,.27,.18,.02], [452,.62,.43,.06],
  [565,.88,.74,.11], [664,1,.93,.13], [750,.96,.92,.34],
  [840,.69,.79,.12], [975,.89,.86,.25], [1090,1,.94,.19],
  [1220,.91,.87,.26], [1345,.61,.71,.10], [1515,.96,.90,.39],
  [1670,.83,.80,.14], [1890,.97,.91,.27], [2150,.80,.84,.05],
  [2320,.70,.76,0], [2450,.39,.50,0], [2620,.12,.19,0], [2810,0,0,0],
];
function viewAt(ms: number) {
  const next=views.findIndex(v=>v[0]>=ms);
  if(next<=0)return views[0];
  const a=views[next-1], b=views[next], v=ease((ms-a[0])/(b[0]-a[0]));
  return a.map((x,i)=>mix(x,b[i],v));
}
function pathBetween(a:string,b:string,t:number) {
  const nums=b.match(/-?(?:\d+(?:\.\d+)?|\.\d+)/g)!.map(Number);
  let i=0;
  return a.replace(/-?(?:\d+(?:\.\d+)?|\.\d+)/g,v=>String(mix(Number(v),nums[i++],t)));
}
function mappedShape(d:string, map:(x:number,y:number)=>Point) {
  return d.replace(/(-?(?:\d+(?:\.\d+)?|\.\d+))\s+(-?(?:\d+(?:\.\d+)?|\.\d+))/g,
    (_,x,y)=>map(Number(x),Number(y)).join(" "));
}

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
    const sole=path(g,foot,"#645025"), nails=path(g,toes,"none","#9c7735",1.6);
    const front=turn<0
      ? "M145 385 C151 392 163 392 170 389 Q175 397 177 406 C180 414 176 419 170 420 C156 423 142 421 135 415 Q133 409 139 402 C143 397 145 392 145 385Z"
      : "M240 404 C246 410 255 409 263 406 Q268 411 269 422 C274 432 268 438 260 438 C251 440 239 440 233 436 Q227 431 233 425 C237 418 242 412 240 404Z";
    const frontToes=turn<0
      ? "M144 414 Q146 409 148 408 M155 418 Q157 412 160 410"
      : "M236 434 Q238 428 241 426 M247 436 Q249 430 252 428";
    return {g,hip,turn,sole,nails,foot,toes,front,frontToes};
  });
  const chest=node("g",rig);chest.setAttribute("data-laugh-torso","");
  const farEye=node("g",chest);farEye.append(source.querySelector(".character-profile-far-eye")!.cloneNode(true));
  const silhouette=path(chest,"",yellow);silhouette.setAttribute("data-laugh-body","");
  const apron=path(chest,"M126 210C130 168 156 131 189 131C225 131 265 168 275 217C285 253 252 286 207 292C158 296 124 268 126 210Z",belly);
  apron.setAttribute("clip-path",bellyMask.ref);
  const sideTone=path(chest,"","var(--character-profile-fill)");
  sideTone.setAttribute("clip-path",bellyMask.ref);
  const arms=node("g",chest);
  const nearArm=path(arms,"",yellow,"#d5962b",2.45);
  const farArm=path(arms,"",yellow,"#d5962b",2.1);
  const fingers="M-14 -7C-12 -13 -7 -14 -2 -8 Q2 -14 6 -10 L10 -4 Q20 -9 23 -4 Q24 -1 16 3 Q26 1 26 6 Q24 9 17 10 Q24 10 21 15 Q16 20 8 20 C-2 20 -14 15 -16 8 Q-18 -1 -14 -7Z";
  const nearPalm=node("g",arms), farPalm=node("g",arms);
  for(const palm of [nearPalm,farPalm])path(palm,fingers,"#574323");
  const faceWindow=node("g",chest);
  faceWindow.setAttribute("clip-path",bellyMask.ref);
  const face=node("g",faceWindow);
  face.setAttribute("data-laugh-face","");

  const lip=path(face,"",ink,ink,2.8);
  const mouthPaint=node("g",face);mouthPaint.setAttribute("clip-path",jawMask.ref);
  const teeth=path(mouthPaint,"","var(--ui-surface)");
  const tongue=path(mouthPaint,"","#ed8144");
  const floatingFar=node("g",face);
  floatingFar.setAttribute("data-laugh-far-eye","");
  const farIris=node("ellipse",floatingFar), farPupil=node("ellipse",floatingFar);
  set(farIris,{cx:0,cy:0,rx:16,ry:18,fill:"var(--character-profile-iris)",stroke:"var(--character-profile-eye-rim)","stroke-width":1.3});
  set(farPupil,{cx:0,cy:1,rx:6.5,ry:7,fill:ink});
  const eye=node("g",face);
  eye.setAttribute("data-laugh-near-eye","");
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
    const [,look,bodyYaw,pitch]=viewAt(ms);
    const H=ease((look-.04)/.91), B=ease(bodyYaw);
    // Project paired facial landmarks around a curved facial plane. A
    // single SVG rotation could never reveal the other eye or move a
    // side mouth between the eyes like this.
    const yaw=mix(-1.01,-.045,look), cy=Math.cos(yaw), sy=Math.sin(yaw);
    const cp=Math.cos(pitch), sp=Math.sin(pitch);
    const project=(x:number,y:number,z:number):Point=>{
      const dx=x*cy+z*sy, depth=z*cy-x*sy;
      const dy=y*cp-depth*sp, lens=1+(depth*cp+y*sp)/980;
      return [(205+dx*lens-portraitX)/portraitScale,(61+dy*lens-portraitY)/portraitScale];
    };
    const farAt=mixP([39,95],project(-21,-12,38),H);
    const nearAt=mixP([117+7*smile,82],project(21,-12,38),H);
    const xFac=(x:number,y:number,mid:number):Point=>{
      const u=(x-mid)*.49, v=portraitY+y*portraitScale-60;
      return mixP([x,y],project(u,v,Math.max(27,44-u*u/92-v*v/145)),H);
    };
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
    const lowerTurn=ease((ms-290)/365)*(1-ease((ms-2400)/390));
    for(const {g,hip,turn,sole,nails,foot,toes,front,frontToes} of feet) {
      const far=turn<0;
      sole.setAttribute("d",pathBetween(foot,front,lowerTurn));
      nails.setAttribute("d",pathBetween(toes,frontToes,lowerTurn));
      g.setAttribute("transform",`translate(${(far?-3:3)*lowerTurn} ${-8*hop+(far?10:-1)*lowerTurn}) rotate(${turn*hop+(far?6:-4)*lowerTurn} ${hip[0]} ${hip[1]})`);
    }
    const angle=head*(.22+.78*reveal)*(1-.54*H), r=angle*Math.PI/180, cs=Math.cos(r), sn=Math.sin(r);
    const t = (x:number,y:number): Point=>{
      const q=P(x,y), w=1-ease((q[1]-74)/68), u=q[0]-pivot[0],v=q[1]-pivot[1];
      return [q[0]+w*(u*(cs-1)-v*sn), q[1]+w*(u*sn+v*(cs-1))];
    };
    const sideTo=(x:number,y:number,fx:number,fy:number,w=H):Point=>{
      const dx=fx-pivot[0],dy=fy-pivot[1],f=1-ease((fy-74)/70);
      return mixP(t(x,y),[fx+f*(dx*(cs-1)-dy*sn),fy+f*(dx*sn+dy*(cs-1))],w);
    };
    const bc=sideTo(20,310,135,150,B), throat=sideTo(27,139,162,89), nose=sideTo(45,76,157,52);
    const dome=sideTo(164,23,207,19), back=sideTo(271,122,254,60), bevel=sideTo(327,228,266,111,B);
    const shoulder=sideTo(380,310,289,151,B);
    const kneeR:Point=[mix(309,311,B),214], hipR:Point=[298,296], bellyEnd:Point=[226,337];
    const hipL:Point=[mix(137,131,B),308], elbowL:Point=[mix(112,109,B),256];
    const body=outline([
      [bc,sideTo(75,248,141,127,B),sideTo(84,197,159,107,B),throat],
      [throat,sideTo(38,125,159,82),sideTo(35,104,155,69),nose],
      [nose,sideTo(75,18,161,28),sideTo(135,16,181,18),dome],
      [dome,sideTo(219,27,229,19),sideTo(249,66,247,37),back],
      [back,sideTo(291,173,257,75),sideTo(303,193,256,91),bevel],
      [bevel,sideTo(353,267,275,123,B),sideTo(369,292,282,139,B),shoulder],
      [shoulder,[mix(316,301,B),166],[mix(309,311,B),192],kneeR],
      [kneeR,[311,244],[317,270],hipR],
      [hipR,[282,322],[249,338],bellyEnd],
      [bellyEnd,[181,345],[mix(151,146,B),327],hipL],
      [hipL,[mix(126,121,B),294],[mix(113,109,B),277],elbowL],
      [elbowL,[mix(111,108,B),226],[mix(115,114,B),179],bc],
    ],.9*reveal);
    set(silhouette,{d:body});set(bellyMask.mask,{d:body});
    set(apron,{d:`M${126+4*B} 210C${130+3*B} 168 ${156+3*B} 131 ${189+11*B} 131
      C${225+8*B} 131 ${265+6*B} 168 ${275+6*B} 217
      C${285+3*B} 253 ${252+5*B} 286 ${207+5*B} 292 C158 296 124 268 ${126+4*B} 210Z`,opacity:.83*ease((embrace-.17)/.61)});
    sideTone.setAttribute("d",`M${270-4*B} 90 C290 119 313 158 315 205
      C329 282 288 343 228 341 Q271 291 275 250 C282 199 279 135 ${270-4*B} 90Z`);
    set(sideTone,{fill:"#d4901f",opacity:.135*B*reveal});
    set(arms,{opacity:ease((embrace-.25)/.68)});
    // Elbows follow the chest; each palm stays close to the middle of the
    // belly. Only the wrists make the small shiver of a belly laugh.
    const h = 2.4 * jaw, wr = 2.7 * Math.sin(ms/76)*jaw;
    const fw=151+h+24*B, nw=190-h+31*B;
    farArm.setAttribute("d",`M${164-14*B} ${131+3*B} C${145-13*B} 136 117 159 110 ${182+4*B}
      C99 209 ${116+11*B} 225 ${fw-8} ${232+wr} L${fw+3} ${216+wr}
      C${135+12*B} 212 126 201 131 186 Q137 168 ${151-9*B} 162`);
    nearArm.setAttribute("d",`M${274-4*B} 128 C296 136 ${308-3*B} 160 ${305-2*B} 180
      C301 212 ${259+9*B} 234 ${nw+4} ${242+wr} L${nw-2} ${223+wr}
      C${225+22*B} 220 ${251+5*B} 204 263 184 Q272 165 267 154`);
    farPalm.setAttribute("transform",`translate(${fw} ${221+wr}) rotate(${24-6*B}) scale(${.92+.08*B} 1)`);
    nearPalm.setAttribute("transform",`translate(${nw} ${230+wr}) scale(${-1+.06*B} 1) rotate(${17+6*B})`);

    const faceTransform=`rotate(${angle} ${pivot[0]} ${pivot[1]}) translate(${portraitX} ${portraitY}) scale(${portraitScale})`;
    set(face,{transform:faceTransform});set(farEye,{transform:faceTransform});
    if(ms>0&&shut<.97)for(const [p,c] of pupils)c.style.transform=p.style.transform;
    const narrow = Math.max(.035, Math.max(0,1-shut)**1.16);
    const headNearSize=mix(1,.69,H);
    eye.setAttribute("transform",`translate(${nearAt[0]} ${nearAt[1]}) scale(${headNearSize} ${headNearSize*narrow}) translate(-117 -82)`);
    farEye.firstElementChild?.setAttribute("transform",`translate(39 95) scale(1 ${narrow}) rotate(15) translate(-39 -95)`);
    const iris=1-ease((shut-.31)/.62), closed=ease((shut-.58)/.40), seen=ease((look-.10)/.56);
    set(eye,{opacity:iris});set(farEye,{opacity:iris*(1-seen)});
    set(floatingFar,{transform:`translate(${farAt[0]} ${farAt[1]}) scale(${mix(.32,1,seen)} ${narrow})`,opacity:iris*seen});
    const closeArc = (x:number,y:number,w:number,amp:number)=>`M${x-w} ${y+2} Q${x} ${y-amp} ${x+w} ${y+1}`;
    set(lids,{d:closeArc(farAt[0],farAt[1],mix(7,20,seen),mix(10,17,seen))
      +closeArc(nearAt[0]-2,nearAt[1],mix(19,21,H),mix(14,18,H)),opacity:closed});
    const L=31+23*smile,R=94+66*smile, YL=143+14*smile, YR=143+9*smile;
    const A:Point=[L+3*jaw,YL],topRight:Point=[R-4*jaw,YR],
      C:Point=[R-1.5*jaw,YR+14*jaw],D:Point=[L+2*jaw,YL+15*jaw];
    const U:Point=[51+28*smile,144+16*smile],V:Point=[73+43*smile,144+10*smile];
    const mouthMap=(x:number,y:number)=>xFac(x,y,(L+R)/2);
    const mouth=outline([
      [A,U,V,topRight],[topRight,[R+2*jaw,YR],[R+3*jaw,YR+7*jaw],C],
      [C,[V[0]+14*jaw,V[1]+92*jaw],[U[0]+3*jaw,U[1]+94*jaw],D],
      [D,[L-1*jaw,YL+9*jaw],[L-2*jaw,YL+2*jaw],A],
    ].map(arc=>arc.map(([x,y])=>mouthMap(x,y)) as unknown as Cubic),ease(jaw/.51));
    set(lip,{d:mouth});set(jawMask.mask,{d:mouth});
    set(teeth,{d:mappedShape(`M${L+6} ${YL+3} C${U[0]} ${U[1]+1} ${V[0]} ${V[1]+1} ${R-6} ${YR+3}
      Q${R-5} ${YR+10} ${R-11} ${YR+13}
      Q${(L+R)/2} ${YL+17} ${L+9} ${YL+12} Q${L+6} ${YL+7} ${L+6} ${YL+3}Z`,mouthMap),opacity:ease((jaw-.17)/.61)});
    set(tongue,{d:mappedShape(`M${L+13} ${YL+52*jaw} C${L+19} ${YL+19*jaw} ${R-29} ${YL+28*jaw} ${R-25} ${YL+49*jaw}
      C${R-26} ${YL+72*jaw} ${L+24} ${YL+74*jaw} ${L+13} ${YL+52*jaw}Z`,mouthMap),opacity:.93*ease((jaw-.38)/.53)});
    const burst=ease((ms-(ms<1200?651:1420))/175)*(1-ease((ms-(ms<1200?822:1597))/168));
    set(laughMarks,{opacity:.76*burst,transform:`translate(${-9*burst} ${-4*burst})`});
    set(tears,{opacity:.78*burst,transform:`translate(${nearAt[0]-119} ${nearAt[1]-82})`});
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
