export const LABELS = {
  pm25: "PM2.5",
  pm10: "PM10 / RSPM",
  no2: "NO₂",
  so2: "SO₂",
  co: "CO",
  o3: "O₃",
  nh3: "NH₃",
};
export const unitLabel = (p) => (p === "co" ? "mg/m³" : "µg/m³");
export const finite = Number.isFinite;

export function predictionSeries(analysis, p, relative = false) {
  const baseline = analysis?.current_pollutants?.[p]?.value;
  const expected = p === "co" ? "mg/m3" : "ug/m3";
  const baselineUnit = analysis?.current_pollutants?.[p]?.unit;
  const usable =
    finite(baseline) &&
    baseline > 0 &&
    baselineUnit === expected;
  const convert = (v) =>
    !finite(v)
      ? null
      : relative
        ? usable
          ? (100 * (v - baseline)) / baseline
          : null
        : v;
  return (analysis?.chart || analysis?.forecast || []).map((r, i) => {
    const reading = r.pollutants?.[p] || {};
    const valid = reading.unit === expected && finite(reading.value);
    const interval = reading.interval90;
    const hasRange =
      valid &&
      finite(interval?.lower) &&
      finite(interval?.upper) &&
      interval.lower <= reading.value &&
      interval.upper >= reading.value;
    return {
      hour: r.horizon_hours ?? i + 1,
      time: r.target_time_utc ?? r.timestamp,
      value: valid ? convert(reading.value) : null,
      range:
        hasRange && (!relative || usable)
          ? [convert(interval.lower), convert(interval.upper)]
          : null,
      calibrationN: interval?.calibration_n ?? null,
      status: reading.status ?? "unavailable",
    };
  });
}

export function changeFromCurrent(current, future) {
  if (
    !finite(current?.value) ||
    !finite(future?.value) ||
    current.unit !== future.unit
  )
    return null;
  return future.value - current.value;
}

export function networkLayout(evidence, stations, point) {
  if (!evidence || !point) return [];
  const coordinates = new Map(stations.map((s) => [s.id, [s.lat, s.lon]]));
  const nodes = evidence.station_ids
    .map((id, i) => {
      const c = coordinates.get(id);
      if (!c || !c.every(finite)) return null;
      return {
        id,
        name: evidence.station_names[i],
        value: evidence.concentrations[i],
        age: evidence.reading_ages_hours[i],
        distance: evidence.distances_km[i],
        dx: (c[1] - point.lon) * 111 * Math.cos((point.lat * Math.PI) / 180),
        dy: (c[0] - point.lat) * 111,
      };
    })
    .filter(Boolean);
  const scale = Math.max(
    1,
    ...nodes.flatMap((n) => [Math.abs(n.dx), Math.abs(n.dy)]),
  );
  return nodes.map((n) => ({
    ...n,
    x: 150 + (110 * n.dx) / scale,
    y: 100 - (73 * n.dy) / scale,
  }));
}
