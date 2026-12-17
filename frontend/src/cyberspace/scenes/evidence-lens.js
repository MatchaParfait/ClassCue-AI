// A view-aligned optical projection onto the existing tilted, physical subtitle
// disk. No extra scene, framebuffer, geometry or animation clock. The small print
// plate is shared by the two wings and only refreshed for a changed excerpt.
// The only "signal" is an actual, mapped, currently presented evidence event.
import { Color, Vector4 } from 'three';
import { SpectralPress } from './spectral-press.js';
import { MATCHED_INK, SPECTRUM_PALETTES } from './spectrum-palette.js';

const lensFragment = /* glsl */`
varying vec2 vScreen;
uniform vec3 uEye, uRight, uUp, uForward, uIce, uFire, uDusk;
uniform vec3 uCloud, uEtch, uSourceInk, uCaustic, uMatchedInk;
uniform float uTanFov, uTime, uAspect, uPixelHeight, uArrival, uPortraitSize, uCharacterReady;
uniform float uPointerActive;
uniform vec2 uPointer;
uniform vec4 uWitness, uPrint;
uniform sampler2D uPrintMap;
uniform sampler2D uAtlas, uCharacterMap;

float glow(float d, float width) { float x=d/width; return 1./(1.+x*x); }
float ray(float t) { return max(0., t)*max(0., t); }
float star(vec2 v, float sr) {
  vec2 a=abs(v)/sr;
  return 2.2/(1.+dot(a,a)*23.) + .34/(1.+a.x*a.x*550.+a.y*a.y*1.6)
    + .54/(1.+a.y*a.y*920.+a.x*a.x*.55);
}

// Nodes return to their own orbit. The moving strokes indicate light, not
// sampled inference activity, confidence, percentage or predicted time left.
vec3 lens(vec2 p, float px, float slope, float face) {
  float r=max(.001,length(p)), t=uTime*.68;
  vec2 n=p/r;
  float theta=atan(p.y,p.x);
  float grazing=clamp(.5+.5*n.y,0.,1.);
  float stroke=max(px*.6,.0035);
  vec3 hot=mix(uIce,uFire,grazing);
  float focus=uWitness.w;
  vec3 hit=uMatchedInk;

  // A double Einstein rim cut from one piece of glass, with dispersed light
  // at its terminator and several much thinner arcs behind the silhouette.
  float d=r-1.03;
  float c=dot(n,vec2(cos(t-.45),sin(t-.45)));
  float edge=glow(d,stroke*1.15);
  float corona=glow(d,.032+grazing*.086);
  float penumbra=glow(d,.26+.16*grazing);
  float cuts=.64+.24*sin(3.*theta-t)+.12*sin(7.*theta+t*1.2);
  float arc=glow(d-.09-.105*grazing,stroke)*(.12+.46*grazing);
  float ghost=glow(d-.26-.17*grazing,stroke*1.25)*(.36+.34*n.x);
  float fringe=glow(d-.065,stroke*.85)+glow(d+.043,stroke*.82);
  vec3 light=hot*(edge*(1.7+3.8*grazing)+corona*(.26+grazing*.64)+penumbra*.125)
    *(.56+cuts*.48+ray(c)*.44);
  light+=uIce*(arc+ghost+.65*fringe)*cuts;
  light+=uDusk*glow(d-.165,.098)*(.3+.34*grazing);
  light+=uFire*star(p-1.03*vec2(cos(t-.45),sin(t-.45)),.29)*1.35;
  light+=uIce*star(p+1.095*vec2(cos(t-.45),sin(t-.45)),.16)*.72;

  // Differential rotation in a foreshortened disk. Sample the actual task
  // atlas (not a separate texture full of decorative pseudo-formulas).
  float drop=.38*exp(-p.x*p.x*.135);
  vec2 disc=vec2(p.x,(p.y+drop)/slope);
  float radius=length(disc), a=atan(disc.y,disc.x);
  float winding=a+t*.52-log(max(1.,radius))*.7;
  float turbulence=.58+.26*cos(7.*winding)+.16*cos(15.*winding+radius);
  float far=1.-smoothstep(1.,7.8,radius);
  float near=smoothstep(.93,1.27,radius);
  float orbit=radius+.05*sin(winding*4.);
  float uvPulse=fract(winding*.15915494);
  float ink=texture2DLodEXT(uAtlas,vec2(uvPulse*2.,radius*.122),clamp(log2(px*345.),0.,7.)).r;
  float vein=glow(orbit-1.82,stroke/slope)+.44*glow(orbit-2.14,stroke/slope);
  float silk=glow(orbit-1.82,.24)+.55*glow(orbit-1.38,.11);
  float strata=.5+.5*sin(radius*44.+turbulence*4.);
  float beam=glow(p.y+drop*.74,.036+.012*abs(p.x));
  float sheen=glow(p.y+drop*.74,.175+.06*abs(p.x));
  float mask=smoothstep(.84,1.1,r)+step(p.y+drop,0.)*(1.-smoothstep(.84,1.1,r));
  light+=(hot*(.68*vein+.18*silk+.026*strata)+uSourceInk*.93*ink+uDusk*(.055+.085*turbulence))
    *near*far*mask*(.38+turbulence*.9);
  light+=(uFire*(.47*beam+.07*sheen)+uIce*glow(p.y+drop*.74,stroke)*1.1)
    *(1.-smoothstep(.25,5.8,abs(p.x)))*(.67+.28*cos(p.x*1.35-t));
  light+=uIce*star(vec2(p.x-1.48,p.y+.20),.26)*1.2;
  light+=uFire*star(vec2(p.x+1.5,p.y+.20),.28);

  // A broken, engraved dial. This is an optical ornament, not a progress ring.
  float angle=theta*.15915494+t*.013;
  float notch=abs(fract(angle*96.)-.5);
  float tooth=abs(fract(angle*12. - .0625)-.5);
  float rule=(1.-smoothstep(.05,.21,notch))*glow(r-1.575,.026);
  float major=(1.-smoothstep(.008,.02,tooth))*glow(r-1.62,.069);
  float plate=glow(r-1.545,stroke*.88)*(.16+.7*smoothstep(.44,.93,sin(angle*18.85)));
  light+=mix(uIce,hit,focus*.82)*(plate*.55+rule*.32+major*.72)*(.75+.25*n.y);
  light+=hit*focus*(glow(r-1.38,.093)*.56+glow(r-1.31,stroke*1.3)*1.4);
  return light*(1.-face*.965);
}

// A single glass fold across the near side of the event horizon. The two
// live inscriptions use the same projected coordinates as the lens; their
// baselines stay upright even when the user rotates the underlying disk.
vec3 spectrum(vec3 light, vec2 p, float px, float face) {
  if (uPrint.z <= 0. || abs(vScreen.x) > .97) return light;
  float x=p.x, dist=abs(x), incoming=step(0.,x);
  float age=uPrint.y, phase=age<0.?-age-1.:age;
  float solved=step(.001,uPrint.x);
  float emerge=smoothstep(1.4,2.14,age);
  float linger=1.-smoothstep(3.66,4.19,phase);
  float present=solved*emerge*linger;
  float fold=x*x/(.95+x*x);
  float bend=-.42+fold*(.77+.134*max(x,0.));
  float boundary=mix(.64,1.,uCharacterReady);
  float side=mix(.96,.434,smoothstep(1.08,1.85,uAspect));
  float pitch=clamp(15.*px*uPrint.z,.125,.50);
  // Keep a short title inside the safe zone as the camera orbits, including
  // narrow portrait screens. Handle longer titles in the normal result card.
  float room=(side-.061+vScreen.x)*px*uPixelHeight*.5*uAspect-x-boundary;
  if(x<0. && solved>.5) pitch=mix(pitch,clamp(room/(uPrint.x+.83),pitch*.69,pitch),emerge);
  if(x>=0. && uPrint.w<0.) {
    float right=(side-.061-vScreen.x)*px*uPixelHeight*.5*uAspect+x-boundary;
    pitch=clamp(right/(abs(uPrint.w)+.89),pitch*.69,pitch);
  }
  float h=p.y-bend;
  if(abs(h)>pitch*2.6) return light;
  float margin=1.-smoothstep(side-.072,side,abs(vScreen.x));
  float rim=smoothstep(.31,1.13,dist);
  float alive=margin*(1.-face)*(1.-smoothstep(1.6,2.6,abs(h)/pitch));
  float scan=glow(dist-1.-mod(phase*2.,4.),.125);
  float edge=abs(h)-pitch*(.28+.62*rim);
  vec3 mint=uMatchedInk;
  vec3 dye=mix(mix(uIce,uEtch,.45),mint,present*(1.-smoothstep(-.3,1.5,x)));
  float rule=glow(edge,px*.73)*(.17+.12*rim+.91*scan)
    +glow(edge-.044,px*.46)*.07+glow(edge,pitch*.25)*.037;
  float throat=glow(h,.038)*glow(dist-.64,.29);
  float track=glow(h,pitch*.88)*(.11+.18*rim);
  float delivery=mix(present,1.,smoothstep(-.64,.64,x));
  float mask=alive*(.26+.74*delivery)*smoothstep(.23,.84,dist);
  float pen=1.-smoothstep(.46,1.24,abs(h)/pitch);
  light*=1.-mask*pen*.989;
  light+=alive*dye*(rule+track*.06+throat*.56)*(.23+.77*delivery)*smoothstep(.25,.82,dist);
  // Droplets are a continuation of the live edge, not arbitrary glyphs.
  float tail=dist-.31;
  float fleck=glow(h-.033*sin(18.*x+phase*3.),px*.80)
    *glow(fract(18.*tail+phase*2.)-.5,.16);
  light+=dye*fleck*glow(dist-.45,.14)*present*alive;
  // Read in ordinary Chinese order. Letters shrink and heat up at the lip;
  // only a matched source_quote releases an actual result on the left.
  if(abs(h)>.67*pitch || delivery<.001 || alive<.001) return light;
  float near=smoothstep(boundary-.03,boundary+.28,dist);
  float flow=min(max(0.,abs(uPrint.w)-3.), max(0.,phase-.58)*1.18+max(0.,phase-1.51)*3.56)*step(0.,uPrint.w);
  float width=pitch*(.83+.17*near);
  float z=(dist-boundary)/pitch;
  float source=z+flow-.78;
  float result=uPrint.x-z+1.35*(1.-emerge)+.62;
  float location=mix(result,source,incoming);
  if(location<0. || location>24.3) return light;
  vec2 uv=vec2(location*42./1024.,mix(.25,.75,incoming)+h/width*42./128.);
  float ink=texture2DLodEXT(uPrintMap,uv,clamp(log2(31.*px/width),0.,5.)).r;
  float fade=mix(present,smoothstep(0.,.18,phase)*(1.-smoothstep(3.69,4.,phase)),incoming);
  vec3 letter=mix(mint,uSourceInk,incoming);
  vec3 heat=mix(uEtch,letter,near);
  return light+heat*smoothstep(.068,.7,ink)*2.08*alive*near*fade;
}

void main(){
  float depth=max(1.,-dot(uEye,uForward));
  vec2 scale=vec2(uAspect,1.);
  vec2 plane=vScreen*scale*depth*uTanFov+vec2(dot(uEye,uRight),dot(uEye,uUp));
  vec2 p=plane/1.94;
  vec2 axis=normalize(vec2(uUp.y,-uRight.y));
  vec2 q=vec2(dot(p,axis),dot(p,vec2(-axis.y,axis.x)));
  float elevation=clamp(abs(uForward.y),.145,.44);
  float r=length(p);
  float px=2.*depth*uTanFov/(1.94*max(uPixelHeight,1.));
  float portrait=0.;
  if(uCharacterReady>.5 && max(abs(plane.x),abs(plane.y))<uPortraitSize*.5){
    portrait=step(.08,texture2D(uCharacterMap,plane/uPortraitSize+.5).a);
  }

  // Sky in the same pass. Two opposing coronas keep the centre luminous
  // and let the stars fade gently beneath the title and result rails.
  float beam=glow(q.y,.62+.11*abs(q.x));
  float wash=glow(q.y-.105*q.x,1.9);
  float hover=glow(length((vScreen-uPointer)*scale),.18)*uPointerActive;
  vec3 sky=(uDusk*(.042*wash+.053*beam)+uIce*(.011*beam+.024*hover))
    *glow(r,3.6)*(1.-.44*dot(vScreen*.8,vScreen*.8));
  // Keep the illuminated sky inside the same pass. These broad painted
  // clouds require no noise lookup, additional texture or motion scheduler.
  vec2 plume=vec2(q.x*.31,(q.y-.32*q.x)*.9);
  sky+=mix(uCloud,uDusk,smoothstep(-2.,2.,q.x))*.09
      *glow(plume.y-1.32,.65)*glow(plume.x+.52,.88);
  sky+=mix(uIce,uDusk,.42)*.095*glow(plume.y+1.74,.83)*glow(plume.x-.95,.86);
  vec3 light=sky;
  if(r<8.){
    light+=lens(q,px,elevation,portrait)*(1.-smoothstep(6.,8.,r))*(1.+.46*hover);
  }
  // A pulse travels ONLY when a real marker has an onscreen inscription.
  // The trail curls from the projected anchor towards the Einstein rim.
  if(uWitness.w>.0001){
    vec2 src=(uWitness.xy*scale*depth*uTanFov+vec2(dot(uEye,uRight),dot(uEye,uUp)))/1.94;
    float extent=max(length(src),.001);
    vec2 radial=src/extent;
    float span=max(.1,extent-1.31);
    float f=clamp((extent-dot(p,radial))/span,0.,1.);
    float amp=min(span*.21,.72);
    float lateral=dot(p,vec2(-radial.y,radial.x))-4.*f*(1.-f)*amp;
    float travel=uWitness.z;
    float taper=glow(f-travel,.24);
    float path=(.25*glow(lateral,.055)+glow(lateral,px*.94))*taper;
    path*=smoothstep(.0,.025,f)*(1.-smoothstep(.975,1.,f));
    vec2 head=radial*(extent-span*travel)+vec2(-radial.y,radial.x)*4.*travel*(1.-travel)*amp;
    float tip=star(p-head,.32)*1.6;
    float wave=glow(length(p-src)-travel*.31,px*1.3)*(1.-travel);
    // As the quoted inscription arrives, its emission expands into a
    // finite aurora. Existing witness gating also suppresses this on
    // offscreen/missing evidence, resetting or reduced motion.
    float front=r-(1.11+2.4*travel*travel);
    float crest=glow(front,.055)*.76+glow(front,.35)*.21;
    float rayMask=dot(p,radial)/max(r,.01);
    float haze=crest*(.11+.89*ray(rayMask))*(1.-smoothstep(.76,1.,travel));
    vec2 trail=head-p;
    vec2 unit=vec2(dot(trail,radial),dot(trail,vec2(-radial.y,radial.x)));
    float flare=star(unit,.64)*.9+glow(length(unit),.2)*.45;
    light+=uWitness.w*(1.-portrait)*
      (uMatchedInk*(path+tip+wave+haze*.54)+uCaustic*(flare+haze*2.05));
  }
  float body=(1.-smoothstep(1.-px,1.+px,r))*(1.-uCharacterReady);
  // A black event horizon, distinct from the transparent portrait variants.
  light*=1.-body*(1.-smoothstep(.89,.995,r))*.98;
  light=spectrum(light,p,px,portrait);
  gl_FragColor=vec4(light*uArrival,max(body,.14*glow(r,4.))*(1.-portrait)*uArrival);
}
`;

export function installEvidenceLens(scene, variant, size) {
  const p = SPECTRUM_PALETTES[variant] ?? SPECTRUM_PALETTES.gravity;
  const color = value => ({ value: new Color(value) });
  const material = scene.hole.material;
  scene.press = new SpectralPress(material.uniforms);
  material.fragmentShader = lensFragment;
  Object.assign(material.uniforms, {
    uIce: color(p.rim), uFire: color(p.white), uDusk: color(p.nebula), uCloud: color(p.cloud),
    uEtch: color(p.edge), uSourceInk: color(p.incoming), uCaustic: color(p.flare),
    uMatchedInk: { value: new Color(...MATCHED_INK) }, uPortraitSize: { value: size ?? 1 },
    uCharacterReady: { value: 0 }, uCharacterMap: { value: null }, uWitness: { value: new Vector4() } });
  // Keep the original star projection and parallax, but shade the nebula
  // inside the lens instead of a second full-screen 3D noise pass.
  scene.stars.group.children[1].visible = false;
  scene.stars.group.children[0].geometry.setDrawRange(0, scene.mobile ? 8000 : 20000);
}

export function updateWitness(uniform, anchor, camera, journey, enabled) {
  uniform.set(0, 0, 0, 0);
  if (!enabled || !anchor || journey.immediate || journey.resetting || !journey.presentationPending) return;
  const point = anchor.center.clone().project(camera);
  if (!(Math.abs(point.x) <= 1 && Math.abs(point.y) <= 1 && Math.abs(point.z) <= 1)) return;
  const t = journey.emphasisAge;
  const flow = Math.min(1, t / 1.26);
  const gain = Math.min(1, t / .22, Math.max(0, (2.25 - t) / .95));
  uniform.set(point.x, point.y, flow * flow * (3 - 2 * flow), gain);
}
