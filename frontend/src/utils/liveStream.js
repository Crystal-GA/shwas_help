import {API_BASE} from './coreApi.js';

/**
 * Open a server-sent-events connection. The backend emits "update" whenever a new
 * data batch lands, so the page refetches at once instead of waiting for its timer.
 * EventSource reconnects by itself; the polling timer stays as a safety net.
 */
export function subscribeLive(onUpdate, onState) {
  if (typeof EventSource === 'undefined') return () => {};
  const source = new EventSource(`${API_BASE}/api/v2/stream`);
  source.addEventListener('update', () => onUpdate());
  source.onopen = () => onState?.('connected');
  source.onerror = () => onState?.('reconnecting');
  return () => source.close();
}