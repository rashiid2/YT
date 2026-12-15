import {AbsoluteFill, interpolate, spring, useCurrentFrame, useVideoConfig} from 'remotion';
import {ACCENT, FONT, INK, glass} from './theme';
import {presence} from './anim';

export type StatCardProps = {
  duration: number;
  title: string; // z. B. "100 kg Bankdrücken"
  value: string; // z. B. "< 1 %"
  label: string; // z. B. "der Menschen weltweit schaffen das"
  note?: string; // Quelle / Hinweis
  highlight?: number; // wie viele von 100 Punkten rot leuchten
  side: 'left' | 'right';
};

/** Statistik-Karte: große Zahl + 100-Punkte-Raster, in dem nur wenige Punkte rot aufleuchten. */
export const StatCard: React.FC<StatCardProps> = ({title, value, label, note, highlight = 1, side}) => {
  const frame = useCurrentFrame();
  const {fps, durationInFrames} = useVideoConfig();
  const p = presence(frame, fps, durationInFrames);
  const num = spring({frame: frame - 8, fps, config: {damping: 11, stiffness: 160}});
  return (
    <AbsoluteFill style={{justifyContent: 'center', alignItems: side === 'left' ? 'flex-start' : 'flex-end', padding: '0 90px'}}>
      <div
        style={{
          ...glass,
          width: 640,
          padding: '30px 36px',
          fontFamily: FONT,
          opacity: p,
          transform: `translateY(${interpolate(p, [0, 1], [40, 0])}px) scale(${interpolate(p, [0, 1], [0.92, 1])})`,
        }}
      >
        <div style={{fontSize: 22, fontWeight: 800, letterSpacing: 2, color: '#3A6FD8', textTransform: 'uppercase'}}>{title}</div>
        <div style={{display: 'flex', alignItems: 'center', gap: 28, marginTop: 14}}>
          <div style={{fontSize: 120, fontWeight: 900, color: ACCENT, lineHeight: 1, transform: `scale(${num})`, transformOrigin: 'left center', whiteSpace: 'nowrap'}}>
            {value}
          </div>
          <div style={{display: 'grid', gridTemplateColumns: 'repeat(10, 16px)', gap: 6}}>
            {Array.from({length: 100}).map((_, i) => {
              const on = i >= 100 - highlight;
              const appear = interpolate(frame, [4 + i * 0.25, 10 + i * 0.25], [0, 1], {extrapolateLeft: 'clamp', extrapolateRight: 'clamp'});
              const glow = on ? spring({frame: frame - 40, fps, config: {damping: 8, stiffness: 200}}) : 0;
              return (
                <div key={i} style={{
                  width: 16, height: 16, borderRadius: 8, opacity: appear,
                  background: on && glow > 0.05 ? ACCENT : 'rgba(14,23,38,0.18)',
                  transform: `scale(${1 + glow * 0.6})`,
                  boxShadow: on && glow > 0.05 ? `0 0 ${14 * glow}px ${ACCENT}` : 'none',
                }} />
              );
            })}
          </div>
        </div>
        <div style={{fontSize: 34, fontWeight: 850, color: INK, marginTop: 18, lineHeight: 1.15}}>{label}</div>
        {note ? <div style={{fontSize: 18, fontWeight: 600, color: 'rgba(14,23,38,0.55)', marginTop: 10}}>{note}</div> : null}
      </div>
    </AbsoluteFill>
  );
};
