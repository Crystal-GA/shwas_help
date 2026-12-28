/** API client + small pure helpers for the new pages (best time, alerts, compare, data, desk). */
import {API_BASE, requestJson, modelRequest} from './coreApi.js';

const BASE = `${API_BASE}/api/v2`;

export async function api(path, {method = 'GET', json, form, headers = {}, signal} = {}) {
  const opts = {method, headers: {...headers}, signal};
  if (json !== undefined) { opts.body = JSON.stringify(json); opts.headers['Content-Type'] = 'application/json'; }
  if (form) opts.body = form;
  try { return await (path.startsWith('/best-time')?modelRequest:requestJson)(`${BASE}${path}`, opts, path.startsWith('/best-time') ? 60000 : 30000); }
  catch (e) {
    if (e.name === 'AbortError' || e.status) throw e;
    if (e.name === 'TimeoutError') throw new Error('The server took too long. Please try again shortly.');
    throw new Error('We could not reach the server. Check your connection and try again.');
  }
}

export const getDirectory = signal => api('/directory/wards', {signal}).then(d => d.wards);
export const getBestTime = (params, signal) => api(`/best-time?${new URLSearchParams(params)}`, {signal});
export const getCompare = (wards, days, signal) => api(`/trends/compare?${new URLSearchParams({wards: wards.join(','), days})}`, {signal});
export const getDataStations = signal => api('/data/stations', {signal});
export const STATIONS_CSV_URL = `${BASE}/data/stations.csv`;

export const alertOptions = () => api('/alerts/options');
export const alertPreview = body => api('/alerts/preview', {method: 'POST', json: body});
export const alertSubscribe = body => api('/alerts/subscriptions', {method: 'POST', json: body});
export const alertVerify = (id, token, code) => api(`/alerts/subscriptions/${id}/verify`, {method: 'POST', json: {token, code}});
export const alertResend = (id, token) => api(`/alerts/subscriptions/${id}/resend`, {method: 'POST', json: {token}});
export const alertRead = (id, token) => api(`/alerts/subscriptions/${id}`, {headers: {'X-Subscription-Token': token}});
export const alertUpdate = (id, token, changes) => api(`/alerts/subscriptions/${id}/update`, {method: 'POST', json: {token, ...changes}});
export const alertTest = (id, token) => api(`/alerts/subscriptions/${id}/test`, {method: 'POST', json: {token}});
export const alertStop = (id, token) => api(`/alerts/subscriptions/${id}/unsubscribe`, {method: 'POST', json: {token}});

const community = '/community';
export const deskCheck = token => api(`${community}/admin/check`, {headers: {'x-admin-token': token}});
export const deskList = (token, signal) => api(`${community}/admin/reports?limit=300`, {headers: {'x-admin-token': token}, signal}).then(d => d.reports);
export const deskAct = (token, id, action, form) => api(`${community}/reports/${id}/${action}`, {method: 'POST', form: form ?? new FormData(), headers: {'x-admin-token': token}});
export const responseStats = () => api(`${community}/response-stats`);

export function store(key, value) {
  try {
    if (value === undefined) { const v = localStorage.getItem(key); return v ? JSON.parse(v) : null; }
    if (value === null) localStorage.removeItem(key); else localStorage.setItem(key, JSON.stringify(value));
  } catch { /* private mode */ }
  return null;
}

// ── time ──
const IST = {timeZone: 'Asia/Kolkata'};
export const istHour = iso => Number(new Date(iso).toLocaleString('en-GB', {...IST, hour: '2-digit', hour12: false})) % 24;
export const hourLabel = iso => new Date(iso).toLocaleTimeString('en-IN', {...IST, hour: 'numeric', hour12: true}).replace(' ', '\u202f').toLowerCase();
export function windowText(startIso, endIso) {
  const a = hourLabel(startIso).split('\u202f'), b = hourLabel(endIso).split('\u202f');
  return a[1] === b[1] ? `${a[0]}–${b[0]} ${b[1]}` : `${a[0]} ${a[1]} – ${b[0]} ${b[1]}`;
}
export function dayWord(iso, now = Date.now()) {
  const d = x => new Date(x).toLocaleDateString('en-CA', IST);
  return d(iso) === d(now) ? 'today' : d(iso) === d(now + 86400000) ? 'tomorrow' : '';
}
export function greeting(now = Date.now()) {
  const h = istHour(new Date(now).toISOString());
  return h < 5 ? 'Still up?' : h < 12 ? 'Good morning' : h < 17 ? 'Good afternoon' : h < 21 ? 'Good evening' : 'Good night';
}
export function fmtAge(hours) {
  if (!Number.isFinite(hours)) return '—';
  if (hours < 1) return `${Math.max(1, Math.round(hours * 60))} min`;
  if (hours < 48) { const h = Math.floor(hours), m = Math.round((hours - h) * 60); return h < 6 && m >= 10 ? `${h} h ${m} min` : `${Math.round(hours)} h`; }
  const d = Math.floor(hours / 24), h = Math.round(hours - d * 24);
  return h ? `${d}d ${h}h` : `${d}d`;
}

// ── best time ──
export const VERDICTS = {
  great: {word: 'Good window', color: '#3E9C78', hint: 'Lower forecast pollution'},
  fine: {word: 'Suitable', color: '#8FA93A', hint: 'Keep the activity comfortable'},
  easy: {word: 'Go easy', color: '#D9A21F', hint: 'Keep it short or gentle'},
  skip: {word: 'Better indoors', color: '#C4483F', hint: 'Limit strenuous outdoor activity'},
  unknown: {word: 'Updating', color: '#87958F', hint: 'Waiting for a qualified forecast'},
};

/** Headline split in three so the middle can be set in italics with a brush underline. */
export function headline(activity) {
  const label = activity?.label?.toLowerCase() ?? 'go out';
  if (!activity || activity.verdict === 'unknown' || !activity.best) return {before: 'Your local ', em: 'outlook is updating', after: '.'};
  const when = windowText(activity.best.start_utc, activity.best.end_utc);
  const day = dayWord(activity.best.start_utc);
  const at = day && day !== 'today' ? `${when} ${day}` : when;
  const phrase=label==='walk'?'a walk':label==='exercise'?'outdoor exercise':label;
  if (activity.verdict === 'great' || activity.verdict === 'fine') return {before: `For ${phrase}, try `, em: at, after: '. It has the lowest available forecast.'};
  if (activity.verdict === 'easy') return {before: `Keep ${phrase} short and easy. A better hour is `, em: at, after: '.'};
  return {before: `Choose an indoor option for ${label}. The lowest outdoor forecast is `, em: at, after: '.'};
}

/** Smooth line through points that never overshoots (monotone cubic). */
export function smoothPath(pts) {
  const n = pts.length, f = v => Math.round(v * 10) / 10;
  if (n === 0) return '';
  if (n === 1) return `M${f(pts[0][0])} ${f(pts[0][1])}`;
  const dx = [], m = [];
  for (let i = 0; i < n - 1; i++) { dx[i] = pts[i + 1][0] - pts[i][0]; m[i] = (pts[i + 1][1] - pts[i][1]) / dx[i]; }
  const t = [m[0]];
  for (let i = 1; i < n - 1; i++) t[i] = m[i - 1] * m[i] <= 0 ? 0 : (m[i - 1] + m[i]) / 2;
  t[n - 1] = m[n - 2];
  for (let i = 0; i < n - 1; i++) {
    if (m[i] === 0) { t[i] = 0; t[i + 1] = 0; continue; }
    const a = t[i] / m[i], b = t[i + 1] / m[i], s = a * a + b * b;
    if (s > 9) { const k = 3 / Math.sqrt(s); t[i] = k * a * m[i]; t[i + 1] = k * b * m[i]; }
  }
  let d = `M${f(pts[0][0])} ${f(pts[0][1])}`;
  for (let i = 0; i < n - 1; i++) {
    const h = dx[i] / 3;
    d += ` C${f(pts[i][0] + h)} ${f(pts[i][1] + t[i] * h)} ${f(pts[i + 1][0] - h)} ${f(pts[i + 1][1] - t[i + 1] * h)} ${f(pts[i + 1][0])} ${f(pts[i + 1][1])}`;
  }
  return d;
}

// ── compare ──
export function changeSentence(summary, days) {
  const span = days === 7 ? 'week' : days === 14 ? 'fortnight' : 'month';
  if (!summary || summary.change_pct == null) return {
    big: summary?.mean != null ? `AQI ${summary.mean}` : 'Latest recorded trend',
    text: summary?.mean != null
      ? `Average over ${summary.days_with_data} reporting ${summary.days_with_data === 1 ? 'day' : 'days'} this ${span}.`
      : 'Choose another ward or time span to explore its recorded readings.',
  };
  const pct = Math.abs(summary.change_pct);
  if (pct < 3) return {big: 'about the same', text: `as the same ${span} last year.`};
  return {big: `${Math.round(pct)}% ${summary.change_pct < 0 ? 'cleaner' : 'higher'}`, text: `than the same ${span} last year.`};
}
/** Split a series into runs of consecutive non-null values so gaps stay gaps. */
export function runs(points) {
  const out = []; let cur = [];
  points.forEach((p, i) => { if (p.aqi == null) { if (cur.length) out.push(cur); cur = []; } else cur.push([i, p.aqi]); });
  if (cur.length) out.push(cur);
  return out;
}

// ── alerts ──
export const LEVEL_WORDS = [
  [101, 'Moderate', 'Sensitive people may start to feel it.'],
  [201, 'Poor', 'Most people should ease off outdoors.'],
  [301, 'Very poor', 'Everyone should limit time outside.'],
];
export function levelWords(aqi) {
  const hit = [...LEVEL_WORDS].reverse().find(([v]) => aqi >= v);
  return hit ? {name: hit[1], plain: hit[2]} : {name: 'Satisfactory', plain: 'Fine for most people, a little sensitive to some.'};
}
export const QUIET = {night: [22, 6], late: [23, 7], off: [0, 0]};
export function quietKey(start, end) { return Object.entries(QUIET).find(([, [a, b]]) => a === start && b === end)?.[0] ?? 'night'; }
export function ageBand(hours, target) {
  const ratio = hours / target;
  return ratio < 0.5 ? 'calm' : ratio < 1 ? 'warm' : 'late';
}
