import {AbsoluteFill, interpolate, useCurrentFrame, useVideoConfig} from 'remotion';
import {ACCENT, FONT, INK, glass} from './theme';
import {presence} from './anim';

export type BadgeCardProps = {
  duration: number;
  icon: string;
  label: string;
  sublabel?: string;
  side: 'left' | 'right';
};

/** Kleine Glass-Plakette unten seitlich, z. B. Ort oder Thema ("📍 Köln · Evoland"). */
export const BadgeCard: React.FC<BadgeCardProps> = ({icon, label, sublabel, side}) => {
  const frame = useCurrentFrame();
  const {fps, durationInFrames} = useVideoConfig();
  const p = presence(frame, fps, durationInFrames);
  return (
    <AbsoluteFill
      style={{
        justifyContent: 'flex-end',
        alignItems: side === 'left' ? 'flex-start' : 'flex-end',
        padding: '0 90px 230px',
      }}
    >
      <div
        style={{
          ...glass,
          borderRadius: 22,
          display: 'flex',
          alignItems: 'center',
          gap: 18,
          padding: '18px 30px 18px 20px',
          fontFamily: FONT,
          opacity: p,
          transform: `translateY(${interpolate(p, [0, 1], [30, 0])}px)`,
        }}
      >
        <div style={{fontSize: 46}}>{icon}</div>
        <div style={{display: 'flex', flexDirection: 'column'}}>
          {sublabel ? (
            <div style={{fontSize: 18, fontWeight: 800, letterSpacing: 2, color: ACCENT, textTransform: 'uppercase'}}>
              {sublabel}
            </div>
          ) : null}
          <div style={{fontSize: 38, fontWeight: 850, color: INK}}>{label}</div>
        </div>
      </div>
    </AbsoluteFill>
  );
};
