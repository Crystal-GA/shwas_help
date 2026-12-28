export const API_BASE = (
  import.meta.env?.VITE_API_BASE_URL || "http://127.0.0.1:8001"
).replace(/\/$/, "");
const pendingGets = new Map();

/** Share simultaneous GETs; one component aborting must not cancel another. */
export async function requestJson(url, {signal, ...options} = {}, timeoutMs = 30000) {
  signal?.throwIfAborted();
  const share = !options.method || options.method === 'GET';
  const key = `${url}:${JSON.stringify(options.headers ?? {})}`;
  let request = share ? pendingGets.get(key) : null;
  if (!request) {
    request = (async () => {
      const timeout = AbortSignal.timeout(timeoutMs);
      const res = await fetch(url, {...options, signal: !share && signal ? AbortSignal.any([signal, timeout]) : timeout});
      let data;
      try { data = await res.json(); }
      catch {
        if (res.ok) {
          const error = new Error('The data service returned an invalid JSON response. Please try again.');
          error.status = res.status || 502;
          throw error;
        }
        data = {};
      }
      if (!res.ok) {
        const detail = data.detail;
        const error = new Error(typeof detail === 'string' ? detail : Array.isArray(detail) ? detail[0]?.msg ?? 'Please check what you entered.' : `Request failed (${res.status})`);
        error.status = res.status;
        error.retryAfter = Number(res.headers?.get?.('Retry-After')) || 0;
        throw error;
      }
      return data;
    })();
    if (share) {
      pendingGets.set(key, request);
      request.finally(() => { if (pendingGets.get(key) === request) pendingGets.delete(key); }).catch(() => {});
    }
  }
  let aborted;
  const cancellation = signal && new Promise((_, reject) => {
    aborted = () => reject(signal.reason ?? new DOMException('Cancelled', 'AbortError'));
    signal.addEventListener('abort', aborted, {once: true});
  });
  try {
    const result = await (cancellation ? Promise.race([request, cancellation]) : request);
    return structuredClone(result);
  } finally {
    if (aborted) signal.removeEventListener('abort', aborted);
  }
}

/** One retry for the server's explicit short capacity backoff, never a fake result. */
export async function modelRequest(url, options = {}, timeoutMs = 60000) {
  try { return await requestJson(url, options, timeoutMs); }
  catch(error) {
    if(error.status!==503 || !(error.retryAfter>0&&error.retryAfter<=5))throw error;
    const signal=options.signal;
    signal?.throwIfAborted();
    await new Promise((resolve,reject)=>{
      const finish=()=>{signal?.removeEventListener('abort',abort);resolve();};
      const timer=setTimeout(finish,error.retryAfter*1000);
      const abort=()=>{clearTimeout(timer);signal?.removeEventListener('abort',abort);reject(signal.reason??new DOMException('Cancelled','AbortError'));};
      signal?.addEventListener('abort',abort,{once:true});
    });
    return requestJson(url,options,timeoutMs);
  }
}

export function coreApi(path, signal) {
  const model=/^(\/forecast\/|\/point|\/context)/.test(path);
  return (model?modelRequest:requestJson)(`${API_BASE}/api/v2${path}`, {signal}, model ? 60000 : 20000);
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
    ? new Date(/(?:Z|[+-]\d{2}:\d{2})$/i.test(value) ? value : `${value}Z`).toLocaleString(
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
