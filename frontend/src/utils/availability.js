export function aqiDisplay(station) {
  if (station?.display_aqi) return {...station.display_aqi,label:station.display_aqi.kind==='current'?'Station AQI':station.display_aqi.label};
  const record = station?.aqi_record ?? (typeof station?.aqi === 'object' ? station.aqi : {});
  const value = record?.aqi ?? (typeof station?.aqi === 'number' ? station.aqi : null);
  const historical = record?.status === 'last_available';
  return {
    value, kind: Number.isFinite(value) ? historical ? 'historical' : 'current' : 'unavailable',
    label: historical ? 'Recorded station AQI' : Number.isFinite(value) ? 'Station AQI' : 'Station record pending',
    as_of_utc: record?.issue_time_utc ?? station?.latest_observed_at_utc,
    source_label: record?.source === 'official_export_last_available' ? 'CPCB downloaded station AQI' : 'Shwas calculated station AQI',
  };
}

export function ageLabel(hours) {
  if (!Number.isFinite(hours)) return 'Date shown below';
  if (hours < 1) return 'Within the last hour';
  if (hours < 24) return `${Math.floor(hours)} h old`;
  return `${Math.floor(hours / 24)} day${hours >= 48 ? 's' : ''} old`;
}

export function forecastNotice(analysis) {
  const statuses = new Set((analysis?.chart ?? []).flatMap(row => Object.values(row.pollutants ?? {}).map(p => p.status)));
  if (statuses.has('stale_or_missing_inputs')) return 'A fresh forecast is on hold because recent qualified readings are incomplete or exceed the freshness limit. Recorded observations are shown below.';
  if (statuses.has('not_training_supported')) return 'This station is outside the supplied model’s validated coverage. Recorded observations remain available below.';
  if (analysis?.error) return 'The forecast service could not provide a current prediction. The latest recorded observations remain available below.';
  return 'A qualified future forecast is not available. The chart below shows actual recorded observations at their original times.';
}

export function recordedSeries(history, parameter='aqi') {
  const rows = (parameter === 'aqi' ? history?.aqi : history?.pollutants?.[parameter]) ?? [];
  const sorted = rows.filter(r => Number.isFinite(r.value) && Number.isFinite(Date.parse(r.time)))
    .map(r => ({...r, timestamp: Date.parse(r.time)})).sort((a,b) => a.timestamp-b.timestamp);
  const result = [];
  for (const row of sorted) {
    const previous = result.at(-1);
    if (previous && row.timestamp-previous.timestamp > 2*3600000)
      result.push({timestamp: previous.timestamp+3600000, value:null});
    result.push(row);
  }
  return result;
}

export function retainedHistory(station) {
  const record=aqiDisplay(station);
  const pollutants=Object.fromEntries(Object.entries(station?.display_pollutants??station?.current_pollutants??{}).map(([p,r])=>[p,
    Number.isFinite(r?.value)&&r.observed_at_utc ? [{value:r.value,time:r.observed_at_utc,unit:r.unit,source:r.basis==='provider_snapshot'?'OpenAQ as-reported snapshot':'Retained station record'}] : []]));
  return {aqi:Number.isFinite(record.value)&&record.as_of_utc?[{value:record.value,time:record.as_of_utc,source:record.source_label}]:[],pollutants};
}
