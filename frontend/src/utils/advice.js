/** Plain-language guidance by AQI band (CPCB bands). Static guidance, not a medical opinion. */
export const STANDARDS = {
  pm25: {label: 'PM2.5', limit: 60, note: '24 h'},
  pm10: {label: 'PM10', limit: 100, note: '24 h'},
  no2: {label: 'NO₂', limit: 80, note: '24 h'},
  so2: {label: 'SO₂', limit: 80, note: '24 h'},
  o3: {label: 'O₃', limit: 100, note: '8 h'},
};

export function advice(aqi) {
  if (!Number.isFinite(aqi)) return [];
  if (aqi <= 50) return [{icon: '🌿', text: 'Air is clean. Enjoy outdoor plans.', tone: 'good'}];
  if (aqi <= 100) return [
    {icon: '🚶', text: 'Fine for most people outdoors.', tone: 'good'},
    {icon: '🫁', text: 'Unusually sensitive people may notice mild effects.', tone: 'ok'},
  ];
  if (aqi <= 200) return [
    {icon: '🏃', text: 'Keep long, hard exercise short or move it indoors.', tone: 'warn'},
    {icon: '🧒', text: 'Children, older adults and people with asthma should take it easy.', tone: 'warn'},
    {icon: '🪟', text: 'Ventilate when traffic is light, and close windows near busy roads.', tone: 'ok'},
  ];
  if (aqi <= 300) return [
    {icon: '😷', text: 'Wear an N95-type mask outdoors.', tone: 'bad'},
    {icon: '🏠', text: 'Avoid outdoor exercise; keep sensitive people indoors.', tone: 'bad'},
    {icon: '🪟', text: 'Keep windows closed near traffic and smoke.', tone: 'warn'},
  ];
  return [
    {icon: '🚨', text: 'Stay indoors as much as possible.', tone: 'bad'},
    {icon: '😷', text: 'Wear an N95-type mask if you must go out.', tone: 'bad'},
    {icon: '🩺', text: 'Seek care if you have breathing trouble or chest pain.', tone: 'bad'},
  ];
}