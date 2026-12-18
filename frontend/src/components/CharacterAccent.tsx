import { useRef } from "react";
import { usePointerGaze } from "./usePointerGaze";

/** Decorative, code-native motifs. Hidden in the preserved square theme. */
export function CharacterEye({ heading = false }: { heading?: boolean }) {
  const eyeRef = useRef<HTMLElement>(null);
  const pupilRef = useRef<HTMLSpanElement>(null);
  usePointerGaze(eyeRef, (x, y) => {
    if (!eyeRef.current || !pupilRef.current) return;
    const travel = Math.min(eyeRef.current.clientWidth, eyeRef.current.clientHeight) * .15;
    pupilRef.current.style.transform = `translate(${x * travel}px, ${y * travel}px)`;
  });
  return <span className={`character-eye${heading ? " character-eye-heading" : ""}`} aria-hidden="true">
    <i ref={eyeRef}><span className="character-eye-pupil" ref={pupilRef} /></i>
  </span>;
}

export function CharacterAccent() {
  const eyeRef = useRef<SVGCircleElement>(null);
  const pupilRef = useRef<SVGCircleElement>(null);
  const farPupilRef = useRef<SVGEllipseElement>(null);
  const silhouette = "M20 310C75 248 84 197 27 139C38 125 35 104 45 76C75 18 135 16 164 23C219 27 249 66 271 122C291 173 303 193 327 228C353 267 369 292 380 310Z";

  usePointerGaze(eyeRef, (dx, dy) => {
    const pupil = pupilRef.current, farPupil = farPupilRef.current;
    if (!pupil || !farPupil) return;
    const x = dx * 10, y = dy * 10;
    pupil.style.transform = `translate(${x}px, ${y}px)`;
    // Counter the far eye's tilt to keep both pupils moving in the same direction.
    const angle = Math.PI / 12;
    farPupil.style.transform = `translate(${(x * Math.cos(angle) + y * Math.sin(angle)) * .15}px, ${(-x * Math.sin(angle) + y * Math.cos(angle)) * .15}px)`;
  });

  return <div className="character-art" aria-hidden="true">
    <div className="character-art-fallback">
      <svg className="character-profile" viewBox="0 0 400 310" fill="none" focusable="false" aria-hidden="true">
        <defs>
          <clipPath id="cc-dough-edge"><path d={silhouette} /></clipPath>
          <radialGradient id="cc-dough" cx=".71" cy=".39" r=".77">
            <stop stopColor="var(--character-card)" />
            <stop offset=".16" stopColor="#ffd471" />
            <stop offset=".61" stopColor="var(--character-profile-fill)" />
            <stop offset=".86" stopColor="#e39924" />
            <stop offset="1" stopColor="#c98219" />
          </radialGradient>
          <radialGradient id="cc-dough-bounce" cx="0.16" cy=".09" r=".4">
            <stop stopColor="#fff4b9" />
            <stop offset=".32" stopColor="#ffdf7b" />
            <stop offset="1" stopColor="#ffda6f" stopOpacity="0" />
          </radialGradient>
          <radialGradient id="cc-dough-chin" cx="0" cy=".55" r=".58">
            <stop stopColor="#a3621d" stopOpacity=".8" />
            <stop offset=".5" stopColor="#c98113" stopOpacity=".4" />
            <stop offset="1" stopColor="#b0691b" stopOpacity="0" />
          </radialGradient>
          <linearGradient id="cc-dough-edge-light" x1="0" x2="1" y1="0" y2="1">
            <stop stopColor="#fffce3" stopOpacity=".9" />
            <stop offset=".3" stopColor="#fff0af" stopOpacity=".3" />
            <stop offset=".7" stopColor="#fff4d0" stopOpacity=".52" />
            <stop offset="1" stopColor="#fff8cd" stopOpacity="0" />
          </linearGradient>
          <radialGradient id="cc-dough-belly" cx=".35" cy=".2" r=".78">
            <stop stopColor="var(--character-belly)" />
            <stop offset="1" stopColor="#e3af56" />
          </radialGradient>
          <radialGradient id="cc-dough-socket">
            <stop stopColor="#b2700c" stopOpacity=".52" />
            <stop offset=".48" stopColor="#b2700c" stopOpacity=".54" />
            <stop offset="1" stopColor="#b2700c" stopOpacity="0" />
          </radialGradient>
          <radialGradient id="cc-dough-iris" cx=".67" cy=".45" r=".71">
            <stop stopColor="#ccdb8a" />
            <stop offset=".63" stopColor="var(--character-profile-iris)" />
            <stop offset="1" stopColor="#527631" />
          </radialGradient>
          <radialGradient id="cc-dough-pupil" cx=".67" cy=".28" r=".61">
            <stop stopColor="#26321d" />
            <stop offset="1" stopColor="var(--character-ink)" />
          </radialGradient>
          <filter id="cc-dough-soft" x="-50%" y="-100%" width="200%" height="300%">
            <feGaussianBlur stdDeviation="4" />
          </filter>
        </defs>
        {/* The smaller, far eye sits behind the face and shares the near gaze. */}
        <g className="character-profile-far-eye" transform="rotate(15 39 95)">
          <ellipse cx="39" cy="95" rx="9" ry="15" fill="var(--character-profile-iris)" />
          <ellipse className="character-profile-far-pupil" ref={farPupilRef} cx="36" cy="96" rx="3.5" ry="7" fill="var(--character-ink)" />
        </g>
        <path className="character-profile-outline" d={silhouette} fill="var(--character-profile-fill)" />
        <g className="cc-dough-light" clipPath="url(#cc-dough-edge)" pointerEvents="none" style={{ display: "none" }}>
          <path d={silhouette} fill="url(#cc-dough-bounce)" />
          <path d={silhouette} fill="url(#cc-dough-chin)" />
          <path d={silhouette} fill="none" stroke="url(#cc-dough-edge-light)" strokeWidth="7" filter="url(#cc-dough-soft)" />
          <path d="M52 74Q97 9 179 30" fill="none" stroke="#fff6d8" strokeOpacity=".52" strokeWidth="3.5" strokeLinecap="round" filter="url(#cc-dough-soft)" />
          <path d="M7 308Q17 244 92 234C131 230 193 272 215 337L2 358Z" fill="url(#cc-dough-belly)" opacity=".88" />
          <ellipse cx="114" cy="89" rx="51" ry="47" fill="url(#cc-dough-socket)" />
          <path d="M32 147Q52 152 94 144" fill="none" stroke="#985d14" strokeWidth="7" strokeLinecap="round" opacity=".45" filter="url(#cc-dough-soft)" />
        </g>
        <path d="M31 143C51 144 73 144 94 143" stroke="var(--character-ink)" strokeWidth="2.8" strokeLinecap="round" />
        <circle className="character-profile-eye" ref={eyeRef} cx="117" cy="82" r="31" fill="var(--character-profile-iris)" stroke="var(--character-profile-eye-rim)" strokeWidth="2" />
        <circle className="character-profile-pupil" ref={pupilRef} cx="117" cy="82" r="14" fill="var(--character-ink)" />
      </svg>
    </div>
  </div>;
}
