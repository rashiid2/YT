import {AbsoluteFill, interpolate, spring, useCurrentFrame, useVideoConfig} from 'remotion';
import {ACCENTS, FONT, INK, glass} from './theme';
import {presence} from './anim';

export type ListCardProps = {
  duration: number;
  title: string;
  items: {icon: string; text: string}[];
  side: 'left' | 'right';
};

/** Glass-Karte mit nummerierten Punkten, die nacheinander einfliegen (wie die Pipeline-Liste). */
export const ListCard: React.FC<ListCardProps> = ({title, items, side}) => {
  const frame = useCurrentFrame();
  const {fps, durationInFrames} = useVideoConfig();
  const p = presence(frame, fps, durationInFrames);
  const stagger = Math.max(4, Math.min(12, Math.floor((durationInFrames * 0.5) / Math.max(1, items.length))));
  return (
    <AbsoluteFill
      style={{justifyContent: 'center', alignItems: side === 'left' ? 'flex-start' : 'flex-end', padding: '0 90px'}}
    >
      <div
        style={{
          ...glass,
          width: 680,
          padding: '30px 30px 24px',
          opacity: p,
          transform: `translateY(${interpolate(p, [0, 1], [40, 0])}px) scale(${interpolate(p, [0, 1], [0.92, 1])})`,
          fontFamily: FONT,
        }}
      >
        <div style={{fontSize: 22, fontWeight: 800, letterSpacing: 2, color: '#3A6FD8', textTransform: 'uppercase', marginBottom: 18}}>
          {title}
        </div>
        {items.map((it, i) => {
          const s = spring({frame: frame - 6 - i * stagger, fps, config: {damping: 14, stiffness: 170}});
          return (
            <div
              key={i}
              style={{
                display: 'flex',
                alignItems: 'center',
                gap: 18,
                marginBottom: 14,
                padding: '14px 18px',
                borderRadius: 18,
                background: 'rgba(255,255,255,0.75)',
                boxShadow: '0 4px 14px rgba(20,40,80,0.12)',
                opacity: s,
                transform: `translateX(${interpolate(s, [0, 1], [side === 'left' ? -40 : 40, 0])}px)`,
              }}
            >
              <div
                style={{
                  width: 46,
                  height: 46,
                  borderRadius: 12,
                  background: ACCENTS[i % ACCENTS.length],
                  color: 'white',
                  fontWeight: 900,
                  fontSize: 24,
                  display: 'flex',
                  alignItems: 'center',
                  justifyContent: 'center',
                  flexShrink: 0,
                }}
              >
                {i + 1}
              </div>
              <div style={{fontSize: 34}}>{it.icon}</div>
              <div style={{fontSize: 32, fontWeight: 750, color: INK, lineHeight: 1.15}}>{it.text}</div>
            </div>
          );
        })}
      </div>
    </AbsoluteFill>
  );
};
