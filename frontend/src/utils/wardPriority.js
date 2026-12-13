/**
 * wardPriority.js: pure helpers for the Ward Priority board (no React, no network).
 * Ranks wards by how many people breathe how much, and suggests screening actions.
 * Suggestions are prompts for an officer to check, never confirmed pollution sources.
 */
import {dominantPollutant} from './aqi.js';

export const TIERS = {
  act: {label: 'Act now', rank: 3},
  watch: {label: 'Watch', rank: 2},
  routine: {label: 'Routine', rank: 1},
  nodata: {label: 'No data', rank: 0},
};

export const ACTIONS = {
  'PM10': ['Water-sprinkle dusty roads and unpaved shoulders', 'Inspect construction and demolition sites for dust cover', 'Check debris and material transport covering'],
  'PM2.5': ['Patrol for open burning of waste and biomass', 'Check traffic corridors and idling hotspots', 'Review nearby landfill or waste-site activity'],
  'NO2': ['Manage congestion on the main corridors at peak hours', 'Check for idling heavy vehicles near junctions'],
  'SO2': ['Verify nearby industrial or fuel-burning units', 'Ask the pollution control board to inspect stack emissions'],
  default: ['Verify the reading against the nearest station before acting', 'Repeat the check at the next hourly update'],
};

export function tierFor(aqi, rankByExposure = 99) {
  if (!Number.isFinite(aqi)) return 'nodata';
  if (aqi > 200 || (aqi > 150 && rankByExposure < 3)) return 'act';
  if (aqi > 100) return 'watch';
  return 'routine';
}

function stationDriver(station) {
  const listed = station.aqi_record?.dominant_pollutants;
  if (Array.isArray(listed) && listed.length) return listed[0];
  return dominantPollutant({pm25: station.pm25, pm10: station.pm10, no2: station.no2, so2: station.so2});
}

/** Most common driver among the stations located in the ward, or null. */
export function wardDriver(ward, stations) {
  const inWard = (stations ?? []).filter(s => s.ward != null && (s.ward === ward.ward_id || s.ward === ward.ward_name));
  const counts = new Map();
  for (const s of inWard) {
    const d = stationDriver(s);
    if (d) counts.set(d, (counts.get(d) ?? 0) + 1);
  }
  return [...counts.entries()].sort((a, b) => b[1] - a[1])[0]?.[0] ?? null;
}

/**
 * Build the ranked board rows.
 * exposure = AQI x population, shown 0-100 relative to the worst ward.
 */
export function buildBoard(wards, stations, now = Date.now()) {
  const rows = (wards ?? []).map(w => {
    const aqi = Number.isFinite(w.aqi) ? Math.round(w.aqi) : null;
    const population = Number.isFinite(w.population) ? w.population : 0;
    const driver = wardDriver(w, stations);
    const recorded = w.recorded_at_utc ? Date.parse(w.recorded_at_utc) : NaN;
    return {
      id: w.ward_id, name: w.ward_name ?? w.ward_id, aqi, category: w.category, population,
      raw: aqi == null ? -1 : aqi * population,
      driver, actions: ACTIONS[driver] ?? ACTIONS.default,
      basis: w.is_estimated ? 'Modelled estimate' : `Measured · ${w.station_count || 1} station${w.station_count > 1 ? 's' : ''}`,
      measured: !w.is_estimated && Number.isFinite(aqi),
      ageHours: Number.isFinite(recorded) ? Math.max(0, (now - recorded) / 3600000) : null,
    };
  });
  const max = Math.max(1, ...rows.map(r => r.raw));
  const byExposure = [...rows].sort((a, b) => b.raw - a.raw);
  return rows.map(r => ({
    ...r,
    score: r.raw < 0 ? null : Math.round((r.raw / max) * 100),
    tier: tierFor(r.aqi, byExposure.indexOf(r)),
  }));
}

export function summarize(rows) {
  const count = tier => rows.filter(r => r.tier === tier).length;
  return {
    act: count('act'), watch: count('watch'), routine: count('routine'), nodata: count('nodata'),
    exposedAbove200: rows.filter(r => r.aqi > 200).reduce((n, r) => n + r.population, 0),
    measured: rows.filter(r => r.measured).length,
    total: rows.length,
  };
}

const SORTERS = {
  score: (a, b) => (b.score ?? -1) - (a.score ?? -1),
  aqi: (a, b) => (b.aqi ?? -1) - (a.aqi ?? -1),
  population: (a, b) => b.population - a.population,
  name: (a, b) => String(a.name).localeCompare(String(b.name), 'en', {numeric: true}),
};

export function filterAndSort(rows, {tier = 'all', query = '', sort = 'score'} = {}) {
  const q = query.trim().toLowerCase();
  return rows
    .filter(r => (tier === 'all' || r.tier === tier) && (!q || String(r.name).toLowerCase().includes(q)))
    .sort(SORTERS[sort] ?? SORTERS.score);
}

/** CSV with spreadsheet-formula guarding for the officer hand-off. */
export function toCsv(rows) {
  const safe = v => {
    let s = String(v ?? '');
    if (/^[=+@-]/.test(s)) s = "'" + s;
    return '"' + s.replaceAll('"', '""') + '"';
  };
  const head = ['Rank', 'Ward', 'AQI', 'Category', 'Population', 'Exposure score', 'Likely driver', 'Priority', 'Data basis', 'Suggested checks'];
  const body = rows.map((r, i) => [i + 1, r.name, r.aqi, r.category, r.population, r.score, r.driver, TIERS[r.tier].label, r.basis, r.actions.join('; ')]);
  return '\uFEFF' + [head, ...body].map(row => row.map(safe).join(',')).join('\r\n');
}
