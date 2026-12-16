import {API_BASE} from './coreApi.js';

/** Ask the backend why data may be stale. deep=true also tests MySQL and the OpenAQ connection. */
export async function fetchHealth(deep = false, signal) {
  const res = await fetch(`${API_BASE}/api/v2/live-health${deep ? '?deep=true' : ''}`, {signal: signal ?? AbortSignal.timeout(deep ? 20000 : 6000)});
  if (!res.ok) throw new Error(`Health check failed (${res.status})`);
  return res.json();
}

/** Ask the collector to sync right now. Throws with a readable message when refused. */
export async function requestSync() {
  const res = await fetch(`${API_BASE}/api/v2/sync-now`, {method: 'POST', signal: AbortSignal.timeout(8000)});
  const body = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(typeof body.detail === 'string' ? body.detail : `Refresh failed (${res.status})`);
  return body;
}