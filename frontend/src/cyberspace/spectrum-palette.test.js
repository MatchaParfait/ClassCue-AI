import { expect, it } from 'vitest';
import { ANALYSIS_VARIANTS, resolveAnalysisVariant } from './preferences';
import { installEvidenceLens } from './scenes/evidence-lens';
import { MATCHED_INK, SPECTRUM_PALETTES } from './scenes/spectrum-palette';

const themeIds = ANALYSIS_VARIANTS.map(v => v.id).filter(id => id !== 'auto');
it('supplies an optical palette for every selectable and automatically resolved theme', () => {
  expect(Object.keys(SPECTRUM_PALETTES).sort()).toEqual([...themeIds].sort());
  for (const model of ['deepseek-v4-flash', 'gpt-5', 'other']) {
    const picks = new Set(Array.from({ length: 24 }, (_, i) => resolveAnalysisVariant('auto', model, 'task-' + i)));
    const expected = model.includes('deepseek') ? ['dafeiyu', 'dafeiyu31', 'dafeiyu-rice']
      : model.includes('gpt') ? ['gpt'] : ['gravity', 'nailong'];
    expect([...picks].sort()).toEqual(expected.sort());
  }
  expect(new Set(Object.values(SPECTRUM_PALETTES).map(p => p.rim)).size).toEqual(themeIds.length);
});

it.each(themeIds)('%s shares the same print plate, sharp incoming ink and green mapped ink', variant => {
  const uniforms = {};
  const scene = { hole: { material: { uniforms } }, mobile: false, stars: {
    group: { children: [{ geometry: { setDrawRange: () => {} } }, { visible: true }] },
  } };
  installEvidenceLens(scene, variant, 3.8);
  const palette = SPECTRUM_PALETTES[variant];
  expect(uniforms.uIce.value.getHexString()).toBe(palette.rim.slice(1));
  expect(uniforms.uSourceInk.value.getHexString()).toBe(palette.incoming.slice(1));
  expect(uniforms.uMatchedInk.value.toArray()).toEqual(MATCHED_INK);
  expect(uniforms.uPrintMap.value).toBeNull();
  expect(uniforms.uCharacterMap.value).toBeNull();
});
