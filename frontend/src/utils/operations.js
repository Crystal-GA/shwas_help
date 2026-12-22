import {API_BASE, requestJson, modelRequest} from './coreApi.js';
export const DESK_KEY='shwas_desk_token';
export function deskToken(){try{return sessionStorage.getItem(DESK_KEY)||'';}catch{return '';}}
export function operations(path, token, {method='GET',body,signal}={}){
  return requestJson(`${API_BASE}/api/v2/operations${path}`, {method,signal,
    headers:{'X-Admin-Token':token,...(body?{'Content-Type':'application/json'}:{})},
    ...(body?{body:JSON.stringify(body)}:{})},60000);
}
export function wardBrief(code,signal){return requestJson(`${API_BASE}/api/v2/ward-brief${code?'/'+encodeURIComponent(code):''}`,{signal},30000);}
export function wardOutlook(code,signal){return modelRequest(`${API_BASE}/api/v2/ward-brief/${encodeURIComponent(code)}/outlook`,{signal},60000);}
export function isoLocal(value){return value?new Date(value).toISOString():null;}
