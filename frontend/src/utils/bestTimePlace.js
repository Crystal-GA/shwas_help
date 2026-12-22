/** Validate saved/GPS input before requesting Mumbai-only activity forecasts. */
export function bestTimePlace(value){
  if(!value||typeof value!=='object')return null;
  if(typeof value.ward==='string'&&value.ward.trim()&&value.ward.length<=12)return {ward:value.ward.trim()};
  if(Number.isFinite(value.lat)&&Number.isFinite(value.lon)&&value.lat>=18.85&&value.lat<=19.35&&value.lon>=72.75&&value.lon<=73.05)return {lat:value.lat,lon:value.lon};
  return null;
}
