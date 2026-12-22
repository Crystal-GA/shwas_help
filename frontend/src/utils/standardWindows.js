import {STANDARDS} from './advice.js';

/** Compare a reference limit only with a qualified matching rolling window. */
export function standardWindows(windows = []) {
  windows = Array.isArray(windows) ? windows : [];
  return Object.entries(STANDARDS).flatMap(([key, standard]) => {
    const reading = windows.find(w => w.parameter === key && w.status === 'available'
      && Number.isFinite(w.concentration) && w.concentration >= 0
      && w.window_hours === Number.parseInt(standard.note, 10)
      && ['ug/m3', 'µg/m³', 'μg/m³'].includes(w.unit));
    return reading ? [{key, ...standard, value: reading.concentration, ratio: reading.concentration / standard.limit}] : [];
  });
}
