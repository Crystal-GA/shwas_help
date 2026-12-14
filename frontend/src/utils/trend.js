/**
 * Choose what the right-panel chart can honestly show.
 *   forecast  : at least 3 future hours -> recent history (solid) + forecast (dashed)
 *   history   : no usable forecast      -> recorded history only, labelled as such
 *   single    : one recorded value
 *   none      : nothing to draw
 */
const HOUR = 3600000;

export function chooseSeries({forecast = [], history = [], now = Date.now()}) {
  const past = (history ?? [])
    .filter(p => Number.isFinite(p.value) && Number.isFinite(p.timestamp))
    .map(p => ({t: p.timestamp, v: p.value}))
    .filter(p => p.t <= now + HOUR && p.t >= now - 48 * HOUR)
    .sort((a, b) => a.t - b.t);
  const future = (forecast ?? [])
    .map(r => ({t: Date.parse(r.timestamp), v: r.aqi, lo: r.aqi_lower, hi: r.aqi_upper}))
    .filter(p => Number.isFinite(p.t) && Number.isFinite(p.v) && p.t > now)
    .sort((a, b) => a.t - b.t);
  if (future.length >= 3) return {mode: 'forecast', past: past.slice(-12), future};
  if (past.length >= 2) return {mode: 'history', past, future: []};
  if (past.length === 1) return {mode: 'single', past, future: []};
  return {mode: 'none', past: [], future: []};
}

/** Direction over the shown points: rising, falling or steady (±8 AQI). */
export function direction(points) {
  if (points.length < 2) return 'steady';
  const delta = points.at(-1).v - points[0].v;
  return delta > 8 ? 'rising' : delta < -8 ? 'falling' : 'steady';
}