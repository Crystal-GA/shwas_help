import {API_BASE} from './coreApi.js';

export const CATEGORIES = [
  {key: 'open_burning', label: 'Open burning', icon: '🔥'},
  {key: 'garbage_burning', label: 'Garbage burning', icon: '🗑️'},
  {key: 'construction_dust', label: 'Construction dust', icon: '🏗️'},
  {key: 'vehicle_smoke', label: 'Vehicle smoke', icon: '🚛'},
  {key: 'industrial_smoke', label: 'Industrial smoke', icon: '🏭'},
  {key: 'odour', label: 'Bad odour', icon: '👃'},
  {key: 'other', label: 'Other', icon: '📍'},
];
export const STATUS_LABELS = {open: 'Open', acknowledged: 'Acknowledged', resolved: 'Resolved', rejected: 'Rejected'};
export const photoUrl = path => (path?.startsWith('http') ? path : `${API_BASE}${path}`);

async function request(path, options) {
  const res = await fetch(`${API_BASE}/api/v2/community${path}`, {signal: AbortSignal.timeout(60000), ...options});
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(typeof data.detail === 'string' ? data.detail : `Request failed (${res.status})`);
  return data;
}

export const listReports = (params = {}) => request(`/reports?${new URLSearchParams(params)}`).then(d => d.reports);
export const getSummary = () => request('/summary');
export const supportReport = id => request(`/reports/${id}/support`, {method: 'POST'});
export const flagReport = id => request(`/reports/${id}/flag`, {method: 'POST'});
export const createReport = form => request('/reports', {method: 'POST', body: form});

/** Shrink a phone photo before upload (faster on mobile data). Falls back to the original file. */
export async function compressImage(file, maxSide = 1280, quality = 0.82) {
  try {
    const bitmap = await createImageBitmap(file, {imageOrientation: 'from-image'});
    const scale = Math.min(1, maxSide / Math.max(bitmap.width, bitmap.height));
    const canvas = document.createElement('canvas');
    canvas.width = Math.round(bitmap.width * scale);
    canvas.height = Math.round(bitmap.height * scale);
    canvas.getContext('2d').drawImage(bitmap, 0, 0, canvas.width, canvas.height);
    const blob = await new Promise(resolve => canvas.toBlob(resolve, 'image/jpeg', quality));
    return blob && blob.size < file.size ? new File([blob], 'photo.jpg', {type: 'image/jpeg'}) : file;
  } catch {
    return file;
  }
}