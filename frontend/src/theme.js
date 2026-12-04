// Shared design tokens and formatters — import from here, not from App.jsx

export const T = {
  bg: '#0e1018', surf: '#161b27', surf2: '#1d2235', border: '#252d3d',
  text: '#e8e6f0', dim: '#8f8da8', blue: '#4299e1', green: '#52b788',
  amber: '#ed8936', red: '#f56565', purple: '#b48af7',
};

export const fmt = (v, d = 2) =>
  v == null ? '—' : Number(v).toLocaleString(undefined, { minimumFractionDigits: d, maximumFractionDigits: d });

export const fmtLarge = (v) => {
  if (v == null) return '—';
  if (v >= 1_000_000) return `${(v / 1_000_000).toFixed(1)}M`;
  if (v >= 1_000)     return `${(v / 1_000).toFixed(1)}k`;
  return Number(v).toLocaleString(undefined, { maximumFractionDigits: 1 });
};
