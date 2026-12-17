import type { AnimationEvent, ReactNode } from "react";
import type { Subtitle } from "../types";
import { AsrLegend, AsrSeal } from "./AsrStudio";
import { PreparationCaption } from "./PreparationCaption";
import type { usePanelTilt } from "./usePanelTilt";

export function AsrFlightArt() {
  return <svg className="asr-flight-art" viewBox="0 0 1240 530" width="1240" height="530"
    preserveAspectRatio="none" fill="none" aria-hidden="true">
    {/* Open arcs pass behind the original single WebGL canvas. These engraved
        marks are not a level meter. Only timestamped words ignite a trail. */}
    <g className="asr-art-orbits">
      <ellipse cx="323" cy="240" rx="298" ry="154" transform="rotate(-12 323 240)" strokeDasharray="1 6" />
      <ellipse cx="323" cy="240" rx="280" ry="138" transform="rotate(-12 323 240)" />
      <path d="M99 297C185 431 481 350 615 244S888 72 1195 109" />
      <path d="M116 286C274 430 511 302 636 215S883 65 1151 86" strokeDasharray="1 7" />
      <path d="M80 357C253 405 375 366 584 325S1014 218 1195 266" />
      <path d="M65 365C239 421 393 370 600 329S998 230 1133 257" strokeDasharray="1 6" />
      <path d="M97 265C121 84 457 50 560 163S785 439 1004 396Q1077 382 1148 355" opacity=".52" />
    </g>
    <g className="asr-art-light">
      <path d="M92 208C104 185 132 164 151 152M436 358Q492 336 535 291M403 359Q535 335 579 326M585 268Q626 238 642 225" />
      <path d="M114 166q1 10 11 11-10 1-11 11-1-10-11-11 10-1 11-11ZM551 124q1 7 8 8-7 1-8 8-1-7-8-8 7-1 8-8ZM1075 372q1 6 7 7-6 1-7 7-1-6-7-7 6-1 7-7" fill="currentColor" stroke="none" />
      <circle cx="532" cy="293" r="3.5" /><circle cx="151" cy="152" r="3" /><circle cx="623" cy="237" r="2" />
    </g>
    <g className="asr-art-stars" fill="currentColor">
      <circle cx="244" cy="116" r="1.1" /><circle cx="439" cy="108" r="1.05" /><circle cx="697" cy="92" r="1.6" />
      <circle cx="1089" cy="205" r="1.2" /><circle cx="890" cy="334" r="1.2" /><circle cx="990" cy="397" r="1.05" />
      <circle cx="329" cy="372" r="1.3" /><circle cx="885" cy="438" r="1.15" /><circle cx="551" cy="392" r="1.2" />
      <circle cx="158" cy="140" r="1.1" /><circle cx="560" cy="79" r="1.2" /><circle cx="583" cy="129" r="1.2" />
    </g>
  </svg>;
}

type Props = {
  preparing: boolean;
  title: string;
  description: string;
  jobId: string;
  lines: Subtitle[];
  hasWords: boolean;
  transcriptError: boolean;
  alignment: boolean;
  interrupted: boolean;
  pipeline: ReactNode;
  configuration: ReactNode;
  transcript: ReactNode;
  telemetry: ReactNode;
  titleTilt: ReturnType<typeof usePanelTilt>;
  transcriptTilt: ReturnType<typeof usePanelTilt>;
  onArrive: () => void;
};

export function AsrPrologue({
  preparing, title, description, jobId, lines, hasWords, transcriptError, alignment,
  interrupted, pipeline, configuration, transcript, telemetry, titleTilt, transcriptTilt, onArrive,
}: Props) {
  const chapter = preparing ? "01" : "02";
  const onEntryAnimation = (event: AnimationEvent<HTMLElement>) => {
    if (event.target === event.currentTarget && event.animationName === "asr-caption-arrive") onArrive();
  };

  return <div className="asr-prologue" data-chapter={chapter} data-words={hasWords}>
    <AsrFlightArt />
    <span key={chapter} className="asr-chapter-ignition" aria-hidden="true" />
    <div className="asr-prologue-rail">{pipeline}</div>
    <div className="asr-chapter-mark" aria-hidden="true"><AsrSeal /><span>声 纹 星 轨<i>CLASSCUE / TRANSCRIPTION</i></span></div>
    <div className="asr-prologue-kit">{configuration}</div>
    <header className="asr-chapter">
      <div className="asr-chapter-tilt" {...titleTilt}><div className="asr-chapter-surface">
      <span className="asr-chapter-index" aria-hidden="true">{chapter}</span>
      <div key={title} className="asr-chapter-title">
        <h2>{title}</h2>
        <p>{description}</p>
      </div>
      <span className="asr-chapter-rule" aria-hidden="true" />
      </div></div>
      {!interrupted && !hasWords && <PreparationCaption waitingFirstText={!preparing} />}
    </header>
    <section className="task-space-transcript asr-caption-float" aria-label="字幕片段" onAnimationEnd={onEntryAnimation} onFocusCapture={onArrive}>
      <div className="asr-caption-tilt" {...transcriptTilt}><div className="asr-caption-pane">
      {hasWords ? transcript : <div className="asr-caption-empty">
        <span aria-hidden="true">···</span>
        <p>{transcriptError ? "实时字幕暂不可用，后台转写仍在继续。" : "首批字幕将在这里逐句出现。"}</p>
      </div>}
      <AsrLegend lines={lines} />
      {alignment && <p className="asr-align-note">分块识别预览，精确时间将在对齐后更新。</p>}
      </div></div>
    </section>
    <section className="task-space-telemetry asr-flight-telemetry" aria-label="实时任务状态">
      <div className="asr-flight-key"><h3>任务总进度</h3><span>任务 / {jobId}</span></div>
      {telemetry}
    </section>
  </div>;
}
