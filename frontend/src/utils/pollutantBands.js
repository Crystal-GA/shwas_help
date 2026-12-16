/**
 * CPCB National AQI sub-index bands per pollutant (ug/m3). Used only to colour charts.
 * Each row: upper limit of Good, Satisfactory, Moderate, Poor, Very poor (above = Severe).
 */
export const BAND_COLORS = ['#3E9C78', '#A3B94F', '#E0B341', '#E08A3C', '#C4483F', '#7A2E3A'];
export const BAND_LABELS = ['Good', 'Satisfactory', 'Moderate', 'Poor', 'Very poor', 'Severe'];
const LIMITS = {
  pm25: [30, 60, 90, 120, 250],
  pm10: [50, 100, 250, 350, 430],
  no2: [40, 80, 180, 280, 400],
  so2: [40, 80, 380, 800, 1600],
  o3: [50, 100, 168, 208, 748],
};

export const hasBands = key => key in LIMITS;

/** Index 0..5 of the band a value falls in, or -1 if unknown. */
export function bandIndex(key, value) {
  const limits = LIMITS[key];
  if (!limits || !Number.isFinite(value)) return -1;
  const i = limits.findIndex(l => value <= l);
  return i === -1 ? 5 : i;
}
export const bandColor = (key, value) => BAND_COLORS[bandIndex(key, value)] ?? '#4a6b5c';

/** Bands to draw behind a chart whose y axis runs 0..yMax. */
export function bandsFor(key, yMax) {
  const limits = LIMITS[key];
  if (!limits) return [];
  const edges = [0, ...limits, Infinity];
  return BAND_COLORS.map((color, i) => ({y1: edges[i], y2: Math.min(edges[i + 1], yMax), color, label: BAND_LABELS[i]})).filter(b => b.y1 < yMax);
}

/** Round up to a tidy axis maximum (1, 2, 2.5, 5 x 10^n). */
export function niceMax(v) {
  if (!Number.isFinite(v) || v <= 0) return 10;
  const pow = 10 ** Math.floor(Math.log10(v));
  const step = [1, 2, 2.5, 5, 10].find(m => m * pow >= v);
  return step * pow;
}