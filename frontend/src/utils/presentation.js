import { POLLUTANTS, aqiColor, ist } from "./coreApi.js";

export function category(value) {
  if (!Number.isFinite(value)) return "Unavailable";
  return value <= 50
    ? "Good"
    : value <= 100
      ? "Satisfactory"
      : value <= 200
        ? "Moderate"
        : value <= 300
          ? "Poor"
          : value <= 400
            ? "Very Poor"
            : "Severe";
}

export function wardStatus(ward) {
  if (ward?.basis==='historical_station_reference') return {label:'Historical AQI reference',detail:`Dated reference from ${ward.reference_station?.name??'a nearby station'}`,loading:false};
  if (ward?.basis==='nearby_station_reference') return {label:'Nearby station reference',detail:`Reference from ${ward.reference_station?.name??'a nearby station'}; not measured across the ward`,loading:false};
  if (ward?.basis === 'pending_estimate') return { label: 'Calculating AQI', detail: 'Checking nearby stations', loading: true };
  if (!Number.isFinite(ward?.aqi)) return { label: 'AQI unavailable', detail: 'No usable estimate available', loading: false };
  const count = ward.count ?? ward.station_ids?.length ?? 0;
  return {
    label: count>0?'Calculated station mean':'Spatially estimated AQI', loading: false,
    detail: count > 0 ? `Mean AQI of ${count} reporting station${count === 1 ? '' : 's'} in this ward; not a ward-wide measurement`
      : ward.estimated || ward.basis === 'representative_point_estimate' ? 'Estimated from nearby stations' : 'Ward AQI',
  };
}

export function wardMapSnapshot(data) {
  return Object.fromEntries(data.wards.map(w => [w.ward_id, {
    aqi:w.aqi, count:w.station_count ?? 0, estimated:w.is_estimated,
    basis:w.basis, ward_name:w.ward_name,recorded_at_utc:w.recorded_at_utc,reference_station:w.reference_station,
  }]));
}

export function stationView(station) {
  const times = Object.values(station.current_pollutants || {})
    .map((p) => p.observed_at_utc)
    .filter(Boolean)
    .sort();
  const ages = Object.values(station.current_pollutants || {})
    .filter((p) => p.value != null)
    .map((p) => p.age_hours)
    .filter(Number.isFinite);
  return {
    ...station,
    aqiValue: station.aqi?.aqi ?? null,
    latest: times.at(-1),
    fresh: ages.some((age) => age <= 3),
  };
}

export function stationFeatures(stations) {
  return {
    type: "FeatureCollection",
    features: stations
      .filter(
        (s) =>
          s.coordinates_verified &&
          Number.isFinite(s.latitude) &&
          Number.isFinite(s.longitude),
      )
      .map((s) => ({
        type: "Feature",
        geometry: { type: "Point", coordinates: [s.longitude, s.latitude] },
        properties: {
          id: s.id,
          name: s.name,
          aqi: s.aqiValue,
          label: s.aqiValue == null ? "—" : String(Math.round(s.aqiValue)),
          color: aqiColor(s.aqiValue),
          fresh: s.fresh,
        },
      })),
  };
}

export function observationLabel(station) {
  return station.latest
    ? `${station.fresh ? "Latest reading" : "Last available"} · ${ist(station.latest)} IST`
    : "No eligible reading";
}

export function latestObservation(stations) {
  return stations
    .map((s) => s.latest)
    .filter(Boolean)
    .sort()
    .at(-1);
}

export const choices = [["aqi", "AQI"], ...Object.entries(POLLUTANTS)];

export function forecastChange(current, future) {
  if (!Number.isFinite(current?.value) || !Number.isFinite(future?.value))
    return null;
  if (current.unit && future.unit && current.unit !== future.unit) return null;
  return future.value - current.value;
}
