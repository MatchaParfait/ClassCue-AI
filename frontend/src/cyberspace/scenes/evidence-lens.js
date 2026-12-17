// A view-aligned optical projection onto the existing tilted, physical subtitle
// disk. No extra scene, framebuffer, geometry upload, animation clock or texture.
// The only "signal" is an actual, mapped, currently presented evidence event.
import { Color, Vector4 } from 'three';

const lensFragment = /* glsl */`
varying vec2 vScreen;
uniform vec3 uEye, uRight, uUp, uForward, uIce, uFire, uDusk;
uniform float uTanFov, uTime, uAspect, uPixelHeight, uArrival, uPortraitSize, uCharacterReady;
uniform float uPointerActive;
uniform vec2 uPointer;
uniform vec4 uWitness;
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
  vec3 hit=vec3(.115,1.,.59);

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
  float ink=texture2DLodEXT(uAtlas,vec2(uvPulse*4.,radius*.15),clamp(log2(px*670.),0.,8.)).r;
  float vein=glow(orbit-1.82,stroke/slope)+.44*glow(orbit-2.14,stroke/slope);
  float silk=glow(orbit-1.82,.24)+.55*glow(orbit-1.38,.11);
  float strata=.5+.5*sin(radius*44.+turbulence*4.);
  float beam=glow(p.y+drop*.74,.036+.012*abs(p.x));
  float sheen=glow(p.y+drop*.74,.175+.06*abs(p.x));
  float mask=smoothstep(.84,1.1,r)+step(p.y+drop,0.)*(1.-smoothstep(.84,1.1,r));
  light+=(hot*(.88*vein+.32*silk+.23*ink+.08*strata)+uDusk*(.15+.24*turbulence))
    *near*far*mask*(.38+turbulence*.9);
  light+=(uFire*(1.46*beam+.25*sheen)+uIce*glow(p.y+drop*.74,stroke)*1.8)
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
    light+=vec3(.13,1.,.65)*(path+tip+wave)*uWitness.w*(1.-portrait);
  }
  float body=(1.-smoothstep(1.-px,1.+px,r))*(1.-uCharacterReady);
  // A black event horizon, distinct from the transparent portrait variants.
  light*=1.-body*(1.-smoothstep(.89,.995,r))*.98;
  gl_FragColor=vec4(light*uArrival,max(body,.14*glow(r,4.))*(1.-portrait)*uArrival);
}
`;

export function installEvidenceLens(scene, variant, size) {
  const isBlue = variant.startsWith('dafeiyu');
  const colors = isBlue ? ['#50c6ff', '#e5ffff', '#514ae0']
    : variant === 'gpt' ? ['#a182ff', '#fff2ff', '#ae42a1']
    : ['#ff9c30', '#fff5c0', '#d44a23'];
  const [uIce, uFire, uDusk] = colors.map(hex => ({ value: new Color(hex) }));
  const material = scene.hole.material;
  material.fragmentShader = lensFragment;
  Object.assign(material.uniforms, { uIce, uFire, uDusk, uPortraitSize: { value: size ?? 1 },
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
