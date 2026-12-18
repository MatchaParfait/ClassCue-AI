// The right wing carries a real subtitle into the lens. A left-hand title
// requires a timed, verbatim match on the same journey as the highlighted
// ribbon. This is a presentation clock, not a simulated inference trace.
import { CanvasTexture, Vector4 } from 'three';

const WIDTH = 1024, EM = 42, PERIOD = 4;
const tidy = text => (text ?? '').slice(0, 160).replace(/\s+/gu, ' ').trim();
function excerpt(value, max) {
  const chars = Array.from(tidy(value));
  return chars.length <= max ? chars.join('') : chars.slice(0, max - 1).join('') + '…';
}

export class SpectralPress {
  constructor(uniforms) {
    this.state = new Vector4();
    uniforms.uPrint = { value: this.state };
    this.image = uniforms.uPrintMap = { value: null };
  }

  update(atlas, anchor, mapping, journey, time, ratio, aspect = 1.9) {
    // The existing, bounded 48-tile selection supplies background material.
    // No candidate / no matching ink means no result, even on an old camera.
    const available = atlas.entries.length;
    const match = !journey.resetting && mapping?.match === 'exact' && anchor &&
      anchor.matched.some(i => atlas.markerByKey.get(anchor.entry.keys[i]) === mapping.id);
    const ambient = available ? atlas.entries[Math.floor(time / PERIOD) % available] : null;
    const active = match && (journey.immediate || journey.presentationPending);
    if (!active && !ambient) {
      this.state.set(0, 0, 0, 0);
      return;
    }
    // A stationary excerpt cannot scroll to disclose its tail. Show a bounded,
    // explicitly elided slice and leave the full text in the accessible card.
    const limit = journey.immediate ? (aspect < 1.1 ? 7 : 11) : 23;
    const source = active ? mapping.source_quote : ambient.text;
    const title = active ? mapping.title : '';
    if (source !== this.line || title !== this.title || limit !== this.limit) {
      this.line = source; this.title = title; this.limit = limit;
      this.print(source, title, limit);
    }
    if (!this.image.value) return;
    // Negative age = unsolved ambient type, positive age = existing evidence
    // travel and arrival. Freezing or reducing motion never starts a timer.
    const age = active ? (journey.immediate ? 2.7 : journey.elapsed) : journey.immediate ? -2 : -1 - time % PERIOD;
    this.state.set(this.advance, age, ratio, journey.immediate ? -this.length : this.length);
  }

  print(line, title, limit) {
    if (!this.image.value) {
      const paper = document.createElement('canvas');
      paper.width = WIDTH; paper.height = 128;
      this.ctx = paper.getContext('2d');
      if (!this.ctx) return;
      this.image.value = new CanvasTexture(paper);
    }
    const ctx = this.ctx;
    ctx.fillStyle = '#000'; ctx.fillRect(0, 0, WIDTH, 128);
    ctx.font = '500 ' + EM + 'px "Noto Experiment", "Microsoft YaHei", sans-serif';
    ctx.textBaseline = 'middle';
    ctx.fillStyle = '#fff';
    const source = excerpt(line, limit);
    this.length = Math.min(24, (ctx.measureText?.(source).width ?? 0) / EM);
    ctx.fillText(source, 0, 32, WIDTH - 4);
    const result = excerpt(title, 11);
    // One compact monochrome plate per new phrase, never a per-frame upload.
    this.advance = result ? (ctx.measureText?.(result).width ?? 0) / EM : 0;
    if (result) ctx.fillText(result, 0, 96);
    this.image.value.needsUpdate = true;
  }

  dispose() { this.image.value?.dispose(); }
}
