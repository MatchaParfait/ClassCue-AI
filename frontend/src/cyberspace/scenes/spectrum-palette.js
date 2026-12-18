// Every optical theme uses the same Spectrum shader and evidence semantics.
// Match the existing gold, ice and lavender artwork without filtering portraits.
const gold = {
  rim: '#f5cf79', white: '#fff6cc', nebula: '#677dbc', cloud: '#6f84b8',
  edge: '#fff2bc', incoming: '#fffdee', flare: '#ffb958',
};
const ice = {
  rim: '#77caff', white: '#e2f6ff', nebula: '#4e68b4', cloud: '#7992bd',
  edge: '#bfebff', incoming: '#f3fbff', flare: '#9fe4ff',
};
export const SPECTRUM_PALETTES = {
  gravity: gold,
  nailong: { ...gold, rim: '#ffcd69', white: '#fff1b5', nebula: '#7178b4', edge: '#ffe4a0', flare: '#ffd36b' },
  dafeiyu: ice,
  dafeiyu31: { ...ice, rim: '#67bdf4', nebula: '#497cae', cloud: '#527ba7', edge: '#afe3fb', flare: '#8ddded' },
  'dafeiyu-rice': { ...ice, rim: '#89d9ff', white: '#f0faff', nebula: '#566eaf', edge: '#def4ff', flare: '#b4e7ff' },
  gpt: { rim: '#bdabfa', white: '#f7edff', nebula: '#846bad', cloud: '#9182b8',
    edge: '#e3cafb', incoming: '#faf4ff', flare: '#cba6ff' },
};

// Authored in linear light. The narrower red/blue range stays distinctly
// mint after tone mapping and compositing over any of the six subtitle fields.
export const MATCHED_INK = [.048, .88, .22];
