import {AbsoluteFill, interpolate, spring, useCurrentFrame, useVideoConfig} from 'remotion';
import {ACCENT, FONT} from './theme';
import {presence} from './anim';

export type KineticTextProps = {
  duration: number;
  words: string[];
  accent?: number; // Index des farbigen Worts
  side: 'left' | 'right';
};

/** Große Wörter neben der Person, Wort für Wort reinspringend (wie "GOES OUT"). */
export const KineticText: React.FC<KineticTextProps> = ({words, accent, side}) => {
  const frame = useCurrentFrame();
  const {fps, durationInFrames} = useVideoConfig();
  const out = presence(frame, fps, durationInFrames);
  const longest = Math.max(...words.map((w) => w.length));
  const size = Math.min(150, Math.round(1100 / Math.max(4, longest)));
  return (
    <AbsoluteFill
      style={{
        justifyContent: 'center',
        alignItems: side === 'left' ? 'flex-start' : 'flex-end',
        padding: '0 110px',
        opacity: out,
      }}
    >
      <div style={{display: 'flex', flexDirection: 'column', alignItems: side === 'left' ? 'flex-start' : 'flex-end'}}>
        {words.map((w, i) => {
          const s = spring({frame: frame - i * 4, fps, config: {damping: 12, stiffness: 180}});
          const y = interpolate(s, [0, 1], [60, 0]);
          return (
            <div
              key={i}
              style={{
                fontFamily: FONT,
                fontWeight: 900,
                fontSize: size,
                lineHeight: 0.95,
                letterSpacing: -2,
                color: i === accent ? ACCENT : 'white',
                textTransform: 'uppercase',
                transform: `translateY(${y}px) scale(${interpolate(s, [0, 1], [0.85, 1])})`,
                opacity: s,
                textShadow: '0 6px 30px rgba(0,0,0,0.55), 0 2px 4px rgba(0,0,0,0.6)',
              }}
            >
              {w}
            </div>
          );
        })}
      </div>
    </AbsoluteFill>
  );
};
