import {API_BASE, requestJson} from './coreApi.js';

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

/** Fetch moderated photos without putting the officer credential in a URL. */
export async function deskPhoto(src, token, signal) {
  const base = new URL(API_BASE);
  const url = new URL(src, base);
  if (url.origin !== base.origin || !/^\/api\/v2\/community\/photos\/[a-f0-9]{32}\.jpg$/.test(url.pathname)) {
    throw new Error('Invalid report photo URL.');
  }
  const response = await fetch(url.href, {headers: {'X-Admin-Token': token}, signal, cache: 'no-store'});
  if (!response.ok) throw new Error('The report photo is unavailable.');
  return response.blob();
}

function request(path, options) {
  return requestJson(`${API_BASE}/api/v2/community${path}`, options);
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
    try { canvas.getContext('2d').drawImage(bitmap, 0, 0, canvas.width, canvas.height); }
    finally { bitmap.close(); }
    const blob = await new Promise(resolve => canvas.toBlob(resolve, 'image/jpeg', quality));
    return blob && blob.size < file.size ? new File([blob], 'photo.jpg', {type: 'image/jpeg'}) : file;
  } catch {
    return file;
  }
}
