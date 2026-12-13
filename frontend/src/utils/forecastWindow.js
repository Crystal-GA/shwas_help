/** Keep elapsed targets out of a chart labelled "next 24 hours". */
export function upcomingHours(rows, now = Date.now()) {
  const byTime = new Map();
  for (const row of rows || []) {
    const target = Date.parse(row.timestamp ?? row.target_time_utc ?? row.time);
    if (Number.isFinite(target) && target > now && target <= now + 24 * 3600000) {
      byTime.set(target, row);
    }
  }
  return [...byTime.entries()].sort((a, b) => a[0] - b[0]).map(([, row]) => row);
}

export function planningReadiness(resources, ward, window, now = Date.now()) {
  const start = Date.parse(window[0]), end = Date.parse(window[1]);
  const active = r => r.active && Number.isFinite(start) && Number.isFinite(end)
    && Date.parse(r.window_start) < end && Date.parse(r.window_end) > start
    && now - Date.parse(r.verified_at) >= 0 && now - Date.parse(r.verified_at) <= 7 * 86400000;
  const road = resources.jobs.some(r => r.ward === ward && active(r)
    && r.dust_confirmed && r.truck_access_confirmed
    && start - Date.parse(r.swept_at) >= 0 && start - Date.parse(r.swept_at) <= 86400000);
  const truck = resources.vehicles.some(r => r.ward === ward && active(r)
    && r.available && r.capacity_l > 0 && r.delivery_l_min > 0);
  const water = resources.water.some(r => active(r) && r.suitable_for_road_washing
    && r.available_l > 0 && r.filling_l_min > 0);
  return [
    {kind:'jobs',ready:road,label:'Roads',action:'Check road jobs',help:'Add an inspected road with tanker access and recent sweeping.'},
    {kind:'vehicles',ready:truck,label:'Trucks',action:'Check trucks',help:'Confirm a truck for this shift, including capacity and water delivery rate.'},
    {kind:'water',ready:water,label:'Water supply',action:'Check water supply',help:'Confirm a permitted supply, available litres and filling hours.'},
  ];
}

export function completionProblem(receipt, now = Date.now()) {
  const start=Date.parse(receipt.actual_start), end=Date.parse(receipt.actual_end);
  if (!Number.isFinite(start)||!Number.isFinite(end)||end<=start)
    return 'Finish time must be later than start time.';
  if (end>now) return 'Record completion after the work has finished.';
  if (receipt.actual_water_l==null||receipt.actual_water_l===''||!Number.isFinite(Number(receipt.actual_water_l))||Number(receipt.actual_water_l)<0||Number(receipt.actual_water_l)>30000)
    return 'Enter recorded water use between 0 and 30,000 litres.';
  if (receipt.distance_km==null||receipt.distance_km===''||!Number.isFinite(Number(receipt.distance_km))||Number(receipt.distance_km)<0||Number(receipt.distance_km)>500)
    return 'Enter recorded distance between 0 and 500 km.';
  if ((receipt.evidence_reference||'').trim().length<5|| (receipt.officer||'').trim().length<2)
    return 'Add the work record reference and responsible officer.';
  return '';
}
