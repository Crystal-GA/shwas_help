export const CATS = [
  { label: 'Good', min: 0, max: 50, color: '#3E9C78' },
  { label: 'Satisfactory', min: 51, max: 100, color: '#A3B94F' },
  { label: 'Moderate', min: 101, max: 200, color: '#E0B341' },
  { label: 'Poor', min: 201, max: 300, color: '#E08A3C' },
  { label: 'Very Poor', min: 301, max: 400, color: '#C4483F' },
  { label: 'Severe', min: 401, max: 500, color: '#7A2E3A' },
];

export function getCategory(aqi) {
  if (aqi == null) return { label: 'No data', min: 0, max: 500, color: '#D5E3DA' };
  for (const c of CATS) if (aqi <= c.max) return c;
  return CATS[CATS.length - 1];
}

export function getAQIColor(aqi) {
  return getCategory(aqi).color;
}


export const AQI_RAMP = [
  [0, '#3E9C78'], [50, '#3E9C78'], [100, '#A3B94F'], [150, '#E0B341'],
  [200, '#E8913A'], [300, '#D9602F'], [400, '#C4483F'], [500, '#7A2E3A'],
];
const hexToRgb = hex => [1, 3, 5].map(i => parseInt(hex.slice(i, i + 2), 16));
const rgbToHex = rgb => '#' + rgb.map(v => Math.round(v).toString(16).padStart(2, '0')).join('');
export function getAQIColorSmooth(aqi) {
  if (!Number.isFinite(aqi)) return '#87958F';
  const v = Math.max(0, Math.min(500, aqi));
  for (let i = 1; i < AQI_RAMP.length; i++) {
    const [hi, hiColor] = AQI_RAMP[i];
    if (v <= hi) {
      const [lo, loColor] = AQI_RAMP[i - 1];
      const t = hi === lo ? 1 : (v - lo) / (hi - lo);
      const a = hexToRgb(loColor), b = hexToRgb(hiColor);
      return rgbToHex(a.map((c, k) => c + (b[k] - c) * t));
    }
  }
  return AQI_RAMP.at(-1)[1];
}
// ── CPCB sub-index breakpoints (same table as backend/app/aqi/breakpoints.py)
// Each band: [concLow, concHigh, indexLow, indexHigh]
const BREAKPOINTS = {
  'PM2.5': [[0, 30, 0, 50], [31, 60, 51, 100], [61, 90, 101, 200], [91, 120, 201, 300], [121, 250, 301, 400], [251, 10000, 401, 500]],
  'PM10': [[0, 50, 0, 50], [51, 100, 51, 100], [101, 250, 101, 200], [251, 350, 201, 300], [351, 430, 301, 400], [431, 10000, 401, 500]],
  'NO2': [[0, 40, 0, 50], [41, 80, 51, 100], [81, 180, 101, 200], [181, 280, 201, 300], [281, 400, 301, 400], [401, 10000, 401, 500]],
  'SO2': [[0, 40, 0, 50], [41, 80, 51, 100], [81, 380, 101, 200], [381, 800, 201, 300], [801, 1600, 301, 400], [1601, 100000, 401, 500]],
};

// Station field name → CPCB pollutant id
const POLLUTANT_FIELDS = { pm25: 'PM2.5', pm10: 'PM10', no2: 'NO2', so2: 'SO2' };

export function subIndex(pollutant, conc) {
  const bands=BREAKPOINTS[pollutant];
  if(!bands || !Number.isFinite(conc) || conc<0)return null;
  let previousC=0,previousI=0;
  for(const band of bands.slice(0,-1)) {
    const upperC=band[1],upperI=band[3];
    if(conc<=upperC)return previousI+(conc-previousC)*(upperI-previousI)/(upperC-previousC);
    previousC=upperC;previousI=upperI;
  }
  const last=bands[bands.length-2][1],before=bands[bands.length-3][1];
  return Math.min(500,400+(conc-last)*100/(last-before));
}

export function dominantPollutant(readings) {
  let best = null, bestIdx = -1;
  for (const [field, id] of Object.entries(POLLUTANT_FIELDS)) {
    const idx = subIndex(id, readings?.[field]);
    if (idx != null && idx > bestIdx) { best = id; bestIdx = idx; }
  }
  return best;
}
export function describeHotspot(h) {
  if(h.screening_parameter && Number.isFinite(h.concentration))return {
    aqi:h.concentration.toFixed(0),category:h.screening_parameter==='pm25'?'PM2.5':'PM10',
    title:`Estimated ${h.screening_parameter==='pm25'?'PM2.5':'PM10'} ${h.concentration.toFixed(1)} µg/m³ · ${h.cluster_size} screened grid cells`,
  };
  const aqi = Math.round(h.estimated_aqi ?? h.lcb ?? 0);
  const parts = [`${h.ward_name ?? 'Hotspot'}: AQI ${aqi}`];
  if (h.method === 'idw') parts.push('interpolated, no uncertainty estimate');
  else if (h.lcb != null) parts.push(`confidence-adjusted floor ${Math.round(h.lcb)}`);
  if (h.cluster_size > 1) parts.push(`${h.cluster_size} adjacent grid cells`);
  return { aqi, category: getCategory(aqi).label, title: parts.join(' · ') };
}
