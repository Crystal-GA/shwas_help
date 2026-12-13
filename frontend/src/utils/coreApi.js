export const API_BASE = (
  import.meta.env?.VITE_API_BASE_URL || "http://127.0.0.1:8001"
).replace(/\/$/, "");
export async function coreApi(path, signal) {
  const res = await fetch(`${API_BASE}/api/v2${path}`, {
    signal: signal
      ? AbortSignal.any([signal, AbortSignal.timeout(180000)])
      : AbortSignal.timeout(180000),
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok)
    throw new Error(
      typeof data.detail === "string"
        ? data.detail
        : `Request failed (${res.status})`,
    );
  return data;
}
export const POLLUTANTS = {
  pm25: "PM2.5",
  pm10: "PM10 / RSPM",
  no2: "NO2",
  so2: "SO2",
  co: "CO",
  o3: "O3",
  nh3: "NH3",
};
export function number(value, digits = 1) {
  return typeof value === "number" && Number.isFinite(value)
    ? value.toFixed(digits)
    : "Unavailable";
}
export function ist(value) {
  return value
    ? new Date(value.endsWith("Z") ? value : `${value}Z`).toLocaleString(
        "en-IN",
        {
          timeZone: "Asia/Kolkata",
          day: "2-digit",
          month: "short",
          year: "numeric",
          hour: "2-digit",
          minute: "2-digit",
        },
      )
    : "Unavailable";
}
export function modelName(value) {
  return (
    {
      sarimax: "SARIMAX",
      bigru: "BiGRU",
      gnn_distance: "Distance GNN",
      spatial_tree: "Spatial tree",
      ordinary_kriging: "Ordinary kriging",
      kriging_prebias: "Kriging + station adjustment",
      tree_bigru_blend: "Tree + BiGRU",
      tree_sarimax_blend: "Tree + SARIMAX",
      tree_core: "Pollutant tree",
      tree_geo: "Geographic tree",
      tree_weather: "Weather tree",
      inception_bigru: "Inception-BiGRU",
      temporal_graph_distance: "Temporal distance GNN",
      temporal_graph_wind: "Temporal wind GNN",
      temporal_graph_attention: "Temporal attention GNN",
      seasonal_ar: "Seasonal autoregression",
      seasonal_persistence: "Seasonal persistence",
      persistence: "Persistence",
    }[value] ||
    value ||
    "Unavailable"
  );
}
export function aqiColor(value) {
  return value == null
    ? "#87958f"
    : value <= 50
      ? "#3e9c78"
      : value <= 100
        ? "#91a640"
        : value <= 200
          ? "#d7a12c"
          : value <= 300
            ? "#d87735"
            : value <= 400
              ? "#c4483f"
              : "#7a2e3a";
}
