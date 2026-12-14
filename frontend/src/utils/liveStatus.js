/** How fresh is a reading? Stations report hourly, so "live" means within about one cycle. */
export function agoText(hours) {
  if (!Number.isFinite(hours)) return 'time not supplied';
  if (hours < 1 / 60) return 'just now';
  if (hours < 1) return `${Math.round(hours * 60)} min ago`;
  if (hours < 24) return `${Math.floor(hours)} h ago`;
  const d = Math.floor(hours / 24);
  return `${d} day${d > 1 ? 's' : ''} ago`;
}

export function freshness(asOf, now = Date.now()) {
  const t = Date.parse(asOf);
  if (!Number.isFinite(t)) return {kind: 'unknown', label: 'Time not supplied', ageHours: null};
  const ageHours = (now - t) / 3600000;
  if (ageHours < -0.1) return {kind: 'unknown', label: 'Future timestamp', ageHours};
  if (ageHours <= 1.5) return {kind: 'live', label: `Live · ${agoText(Math.max(0, ageHours))}`, ageHours};
  if (ageHours <= 6) return {kind: 'recent', label: `Recent · ${agoText(ageHours)}`, ageHours};
  return {kind: 'history', label: `Last record · ${agoText(ageHours)}`, ageHours};
}