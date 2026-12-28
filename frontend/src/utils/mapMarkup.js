import {getAQIColor, getCategory} from './aqi.js';
import {ist} from './coreApi.js';
import {wardStatus} from './presentation.js';

// MapLibre's HTML APIs bypass React's text escaping. Apply this at each text
// and quoted-attribute boundary; never interpolate source-provided CSS.
export const escapeHtml = value => String(value ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;', '<':'&lt;', '>':'&gt;', '"':'&quot;', "'":'&#39;'}[c]));

export function wardTooltipHtml(properties, data = {}) {
  const id = properties.wardCode ?? properties.name;
  const name = data.ward_name ?? properties.wardName ?? id;
  const status = wardStatus(data);
  const category = Number.isFinite(data.aqi) ? getCategory(data.aqi) : null;
  const population = n => n == null ? 'N/A' : Number(n).toLocaleString('en-IN');
  return `<div class="shwas-popup-inner shwas-ward-tooltip" data-ward="${escapeHtml(id)}">
    <div class="shwas-popup-name">${escapeHtml(name !== id ? `${name} (${id})` : id)}</div>
    <div class="shwas-popup-pop">Population (BMC Census 2011): ${population(properties.population)}</div>
    <div class="shwas-popup-pop">Slum residents (ward total, 2011): ${population(properties.slumPopulation)}</div>
    <div class="shwas-popup-pop">${escapeHtml(status.detail)}${data.recorded_at_utc ? ` · ${escapeHtml(ist(data.recorded_at_utc))} IST` : ''}</div>
    ${category ? `<div class="shwas-popup-aqi" style="color:${category.color}"><span class="aqi-chip" style="background:${category.color}">${data.aqi}</span><span class="shwas-popup-cat">${category.label}${data.estimated || data.basis === 'representative_point_estimate' ? ' (estimated)' : ''}</span></div>`
      : `<div class="shwas-popup-aqi shwas-popup-nodata" aria-live="polite">${escapeHtml(status.label)}</div>`}
  </div>`;
}

export function stationTooltipHtml(p) {
  const color = getAQIColor(p.aqi);
  const time = p.reading_date ?? (p.updated_at ? `${ist(p.updated_at)} IST` : 'Time unavailable');
  return `<div class="shwas-popup-inner shwas-station-tooltip">
    <div class="shwas-popup-name">${escapeHtml(p.name)}</div>
    <div class="shwas-popup-sub">${escapeHtml([p.agency, p.ward ? 'Ward ' + p.ward : null].filter(Boolean).join(' · '))}</div>
    <div class="shwas-popup-aqi" style="color:${color}">
      <span class="aqi-chip" style="background:${color}">${escapeHtml(p.aqi ?? '—')}</span>
      <span class="shwas-popup-cat">${getCategory(p.aqi).label}</span>
    </div>
    <div class="shwas-popup-pollutants">
      <span>PM2.5: ${escapeHtml(p.pm25 ?? '—')} µg/m³</span>
      <span>PM10: ${escapeHtml(p.pm10 ?? '—')} µg/m³</span>
    </div>
    <div class="shwas-popup-time">${escapeHtml(p.reading_basis ?? 'Latest station record')} · ${escapeHtml(time)}</div>
  </div>`;
}
