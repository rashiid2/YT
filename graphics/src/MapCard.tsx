import {useEffect, useMemo, useState} from 'react';
import {
  AbsoluteFill,
  continueRender,
  delayRender,
  interpolate,
  spring,
  staticFile,
  useCurrentFrame,
  useVideoConfig,
  Easing,
} from 'remotion';
import {ACCENT, ACCENTS, FONT, INK, glass} from './theme';
import {presence} from './anim';

type Pt = {name: string; lat: number; lon: number; icon?: string};

export type MapCardProps = {
  duration: number;
  title?: string;
  from?: Pt; // Startort der Route (optional)
  to: Pt; // Zielstadt
  pins?: Pt[]; // Orte in der Zielstadt (erscheinen nach dem Reinzoomen)
  progress?: number; // Fortschritts-Update: Auto fährt bis hierhin (0–1), kein Zoom in die Stadt
  progressFrom?: number; // ab hier (z. B. Stand vom letzten Update)
  eta?: string; // z. B. "noch 1,5 h"
  side: 'left' | 'right';
};

type Geo = {germany: number[][][]; rhine: number[][][]};

const W = 720;
const H = 640;

/** Animierte Karte: Route durch Deutschland, dann Zoom in die Zielstadt mit Pins. */
export const MapCard: React.FC<MapCardProps> = ({title, from, to, pins = [], progress, progressFrom = 0, eta, side}) => {
  const frame = useCurrentFrame();
  const {fps, durationInFrames} = useVideoConfig();
  const [geo, setGeo] = useState<Geo | null>(null);
  const [handle] = useState(() => delayRender('Kartendaten laden'));
  useEffect(() => {
    fetch(staticFile('geo/germany.json'))
      .then((r) => r.json())
      .then((g) => {
        setGeo(g);
        continueRender(handle);
      });
  }, [handle]);

  // Projektion (equirektangulär mit Breitenkorrektur), auf Deutschland eingepasst
  const proj = useMemo(() => {
    const lat0 = 51.1;
    const k = Math.cos((lat0 * Math.PI) / 180);
    const [minX, maxX, minY, maxY] = [5.8 * k, 15.1 * k, -55.1, -47.2];
    const s = Math.min((W - 80) / (maxX - minX), (H - 60) / (maxY - minY));
    const ox = (W - (maxX - minX) * s) / 2;
    const oy = (H - (maxY - minY) * s) / 2;
    return (lon: number, lat: number): [number, number] => [ox + (lon * k - minX) * s, oy + (-lat - minY) * s];
  }, []);

  const p = presence(frame, fps, durationInFrames);
  const routeEnd = Math.round(durationInFrames * 0.42);
  const zoomStart = from ? routeEnd + 6 : 10;
  const zoomEnd = zoomStart + 24;
  const tracking = progress !== undefined && !!from;
  const route = tracking
    ? interpolate(frame, [8, Math.round(durationInFrames * 0.6)], [progressFrom, progress as number], {
        extrapolateLeft: 'clamp', extrapolateRight: 'clamp', easing: Easing.inOut(Easing.cubic)})
    : from
    ? interpolate(frame, [10, routeEnd], [0, 1], {extrapolateLeft: 'clamp', extrapolateRight: 'clamp', easing: Easing.inOut(Easing.cubic)})
    : 1;
  const zoomT = tracking ? 0 : interpolate(frame, [zoomStart, zoomEnd], [0, 1], {
    extrapolateLeft: 'clamp',
    extrapolateRight: 'clamp',
    easing: Easing.inOut(Easing.cubic),
  });
  const zoom = Math.pow(42, zoomT); // exponentiell = gleichmäßiges Reinzoomen
  const [tx, ty] = proj(to.lon, to.lat);
  const cx = interpolate(zoomT, [0, 1], [W / 2, tx]);
  const cy = interpolate(zoomT, [0, 1], [H / 2, ty]);
  let transform = `translate(${W / 2} ${H / 2}) scale(${zoom}) translate(${-cx} ${-cy})`;
  let trackZoom = 1;
  if (tracking && from) {
    // Fortschritts-Karte: auf die Strecke einpassen statt ganz Deutschland
    const [fx0, fy0] = proj(from.lon, from.lat);
    const dist = Math.hypot(fx0 - tx, fy0 - ty);
    trackZoom = Math.max(1, Math.min(5, (W * 0.6) / Math.max(1, dist)));
    transform = `translate(${W / 2} ${H / 2 + 30}) scale(${trackZoom}) translate(${-(fx0 + tx) / 2} ${-(fy0 + ty) / 2})`;
  }

  const path = (ring: number[][]) => ring.map(([lon, lat], i) => `${i ? 'L' : 'M'}${proj(lon, lat).join(',')}`).join('') + 'Z';
  const line = (l: number[][]) => l.map(([lon, lat], i) => `${i ? 'L' : 'M'}${proj(lon, lat).join(',')}`).join('');

  // Route als Bogen
  let routeD = '';
  let car: [number, number] | null = null;
  if (from) {
    const [fx, fy] = proj(from.lon, from.lat);
    const mx = (fx + tx) / 2;
    const my = (fy + ty) / 2 - 60;
    routeD = `M${fx},${fy} Q${mx},${my} ${tx},${ty}`;
    const t = route;
    car = [(1 - t) * (1 - t) * fx + 2 * (1 - t) * t * mx + t * t * tx, (1 - t) * (1 - t) * fy + 2 * (1 - t) * t * my + t * t * ty];
  }
  const inv = 1 / (tracking ? trackZoom : zoom); // Größen im Kartenraum konstant halten
  const pinDrop = spring({frame: frame - (from && !tracking ? routeEnd - 4 : 6), fps, config: {damping: 10, stiffness: 200}});

  return (
    <AbsoluteFill style={{justifyContent: 'center', alignItems: side === 'left' ? 'flex-start' : 'flex-end', padding: '0 80px'}}>
      <div
        style={{
          ...glass,
          background: 'linear-gradient(145deg, rgba(255,255,255,0.97) 0%, rgba(240,246,255,0.95) 100%)',
          width: W,
          padding: 0,
          overflow: 'hidden',
          opacity: p,
          transform: `translateY(${interpolate(p, [0, 1], [40, 0])}px) scale(${interpolate(p, [0, 1], [0.92, 1])})`,
          fontFamily: FONT,
        }}
      >
        <div style={{padding: '22px 28px 0', display: 'flex', justifyContent: 'space-between', alignItems: 'baseline'}}>
          <div style={{fontSize: 22, fontWeight: 800, letterSpacing: 2, color: '#3A6FD8', textTransform: 'uppercase'}}>
            {title ?? 'Route'}
          </div>
          <div style={{fontSize: 30, fontWeight: 900, color: INK}}>
            {tracking && eta ? eta : zoomT > 0.5 ? to.name : from ? `${from.name} → ${to.name}` : to.name}
          </div>
        </div>
        <svg width={W} height={H} style={{display: 'block'}}>
          <defs>
            <linearGradient id="land" x1="0" y1="0" x2="0" y2="1">
              <stop offset="0" stopColor="#EAF1FF" />
              <stop offset="1" stopColor="#D6E3FB" />
            </linearGradient>
          </defs>
          <g transform={transform}>
            {/* dezentes Straßenraster für die Stadtansicht */}
            <g opacity={zoomT * 0.5}>
              {Array.from({length: 41}).map((_, i) => (
                <g key={i}>
                  <line x1={tx - 60} x2={tx + 60} y1={ty - 60 + i * 3} y2={ty - 60 + i * 3} stroke="#C9D8F5" strokeWidth={0.6 * inv} />
                  <line y1={ty - 60} y2={ty + 60} x1={tx - 60 + i * 3} x2={tx - 60 + i * 3} stroke="#C9D8F5" strokeWidth={0.6 * inv} />
                </g>
              ))}
            </g>
            {geo?.germany.map((ring, i) => (
              <path key={i} d={path(ring)} fill="url(#land)" fillOpacity={1 - zoomT * 0.6} stroke="#9DB5E6" strokeWidth={2 * inv} />
            ))}
            {geo?.rhine.map((l, i) => (
              <path key={i} d={line(l)} fill="none" stroke="#4C8DF6" strokeWidth={(2 + zoomT * 5) * inv} strokeLinecap="round" opacity={0.85} />
            ))}
            {from ? (
              <>
                {tracking ? (
                  <path d={routeD} fill="none" stroke={INK} strokeWidth={4 * inv} opacity={0.18}
                    strokeDasharray={`${10 * inv} ${10 * inv}`} strokeLinecap="round" />
                ) : null}
                <path d={routeD} fill="none" stroke={ACCENT} strokeWidth={5 * inv} strokeDasharray={`${14 * inv} ${10 * inv}`}
                  pathLength={1} style={{strokeDasharray: `${route} 1`}} strokeLinecap="round" opacity={1 - zoomT} />
                <circle cx={proj(from.lon, from.lat)[0]} cy={proj(from.lon, from.lat)[1]} r={9 * inv} fill={INK} opacity={1 - zoomT} />
                <text x={proj(from.lon, from.lat)[0] + 14 * inv} y={proj(from.lon, from.lat)[1] + 8 * inv} fontSize={24 * inv} fontWeight={800} fill={INK} opacity={1 - zoomT}>
                  {from.name}
                </text>
                {car && (route < 1 || tracking) ? (
                  <text x={car[0]} y={car[1]} fontSize={38 * inv} textAnchor="middle" dominantBaseline="middle">🚗</text>
                ) : null}
              </>
            ) : null}
            <g transform={`translate(${tx} ${ty}) scale(${inv * pinDrop})`} opacity={1 - zoomT * 0.6}>
              <circle r={12} fill={ACCENT} stroke="white" strokeWidth={4} />
              <text x={tracking && from && from.lon > to.lon ? -18 : 18} y={8} fontSize={26} fontWeight={900} fill={INK}
                textAnchor={tracking && from && from.lon > to.lon ? 'end' : 'start'}>{zoomT < 0.5 ? to.name : ''}</text>
            </g>
            {pins.map((pin, i) => {
              const [px, py] = proj(pin.lon, pin.lat);
              const s = spring({frame: frame - zoomEnd - i * 8, fps, config: {damping: 11, stiffness: 190}});
              const left = px > tx + 1e-6; // Pins rechts vom Zentrum bekommen ihr Label links
              const dy = (i - (pins.length - 1) / 2) * 70; // Labels gestaffelt, damit nichts überlappt
              const dx = left ? -70 : 70;
              const lw = 20 + 15 * (pin.name.length + 2);
              return (
                <g key={i} transform={`translate(${px} ${py}) scale(${inv * s})`}>
                  <line x1={0} y1={0} x2={dx} y2={dy} stroke={INK} strokeWidth={2.5} opacity={0.5} />
                  <circle r={10} fill={ACCENTS[i % ACCENTS.length]} stroke="white" strokeWidth={4} />
                  <g transform={`translate(${dx} ${dy})`}>
                    <rect x={left ? -lw : 0} y={-26} width={lw} height={52} rx={16} fill="white" opacity={0.96}
                      stroke={ACCENTS[i % ACCENTS.length]} strokeWidth={2} />
                    <text x={left ? -lw + 14 : 14} y={9} fontSize={24} fontWeight={800} fill={INK}>
                      {(pin.icon ?? '📍') + ' ' + pin.name}
                    </text>
                  </g>
                </g>
              );
            })}
          </g>
        </svg>
      </div>
    </AbsoluteFill>
  );
};
