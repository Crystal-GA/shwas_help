import React from 'react';

const P = {
  walk: 'M13 4.6a1.6 1.6 0 100 .01M12 8.5l-2.5 4 2.5 2.5V20M12 8.5l3 3h2.5M9.5 12.5L7 15',
  run: 'M14 4.6a1.6 1.6 0 100 .01M11 8l-3 3 3 2 1 4-2 3M11 8l4 1 2 3M12 13l3 1.5 1 3.5',
  ball: 'M12 3.5a8.5 8.5 0 100 17 8.5 8.5 0 000-17zM3.7 12h16.6M12 3.5c3 2.7 3 14.3 0 17M12 3.5c-3 2.7-3 14.3 0 17',
  bell: 'M6 16v-5a6 6 0 0112 0v5l1.5 2h-15zM10 20a2 2 0 004 0',
  chat: 'M4 5h16v11H9l-5 4z',
  phone: 'M8 3h8a1 1 0 011 1v16a1 1 0 01-1 1H8a1 1 0 01-1-1V4a1 1 0 011-1zM11 18h2',
  pin: 'M12 21s7-6 7-11a7 7 0 10-14 0c0 5 7 11 7 11zM12 12a2 2 0 100-4 2 2 0 000 4z',
  camera: 'M4 8h3l1.5-2h7L17 8h3v11H4zM12 17a3.5 3.5 0 100-7 3.5 3.5 0 000 7z',
  check: 'M5 12.5l4.5 4.5L19 7.5',
  download: 'M12 4v11m0 0l-4-4m4 4l4-4M5 20h14',
  clock: 'M12 3.5a8.5 8.5 0 100 17 8.5 8.5 0 000-17zM12 7.5V12l3 2',
  search: 'M11 18a7 7 0 110-14 7 7 0 010 14zM20 20l-4-4',
  arrow: 'M5 12h14m-5-5l5 5-5 5',
  close: 'M6 6l12 12M18 6L6 18',
  share: 'M12 4v11M8 8l4-4 4 4M5 13v7h14v-7',
  chart: 'M4 19h16M7 16v-5M12 16V7M17 16v-8',
  shield: 'M12 3l8 3v6c0 5-3.5 8-8 9-4.5-1-8-4-8-9V6z',
  plus: 'M12 5v14M5 12h14',
  sun: 'M12 8a4 4 0 100 8 4 4 0 000-8zM12 3v2M12 19v2M3 12h2M19 12h2M5.6 5.6L7 7M17 17l1.4 1.4M5.6 18.4L7 17M17 7l1.4-1.4',
};
export function Icon({name, size = 20, className = '', ...rest}) {
  return (
    <svg className={`eth-icon ${className}`} width={size} height={size} viewBox="0 0 24 24" fill="none" stroke="currentColor"
      strokeWidth="1.7" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true" {...rest}><path d={P[name]}/></svg>
  );
}

/** Page shell: warm paper, slow morning haze, grain. Scrolls inside the app frame. */
export function EthPage({children, className = ''}) {
  return (
    <main className={`eth-page ${className}`}>
      <span className="eth-haze eth-haze--a" aria-hidden="true"/><span className="eth-haze eth-haze--b" aria-hidden="true"/>
      <div className="eth-wrap">{children}</div>
    </main>
  );
}
export const Rise = ({i = 0, as: Tag = 'div', className = '', children, ...rest}) => (
  <Tag className={`eth-rise ${className}`} style={{'--i': i}} {...rest}>{children}</Tag>
);
export const Brush = ({children}) => <span className="eth-brush">{children}</span>;
export function Skeleton({lines = 3, label = 'Loading'}) {
  return <div className="eth-skel" role="status" aria-label={label} aria-busy="true">{Array.from({length: lines}, (_, i) => <span key={i} style={{width: `${88 - i * 14}%`}}/>)}</div>;
}
export function Notice({tone = 'info', children, action}) {
  return <div className={`eth-notice eth-notice--${tone}`} role={tone === 'error' ? 'alert' : 'status'}><span>{children}</span>{action}</div>;
}