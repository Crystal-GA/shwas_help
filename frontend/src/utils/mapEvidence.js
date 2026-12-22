/** Cluster observations visually without claiming they are distinct incidents. */
export function evidenceGroups(sites,project,radius=30){
  const groups=[];
  for(const site of sites??[]){
    if(!Number.isFinite(site.lat)||!Number.isFinite(site.lon))continue;
    const p=project([site.lon,site.lat]);
    let group=groups.find(g=>g.kind===site.kind&&Math.hypot(g.x-p.x,g.y-p.y)<radius);
    if(!group){group={kind:site.kind,lat:site.lat,lon:site.lon,x:p.x,y:p.y,sites:[]};groups.push(group);}
    group.sites.push(site);
  }
  return groups;
}
