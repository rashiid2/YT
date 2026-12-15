import {AbsoluteFill, interpolate, random, spring, useCurrentFrame, useVideoConfig} from 'remotion';
import {ACCENT, ACCENTS, FONT} from './theme';
import {presence} from './anim';

export type CelebrationProps = {
  duration: number;
  words: string[]; // z. B. ["ANGEKOMMEN!"]
  emoji?: string;
  side: 'left' | 'right';
};

const PIECES = 140;

/** Kleine Feier: Konfetti-Explosion aus beiden unteren Ecken + großes Wort. */
export const Celebration: React.FC<CelebrationProps> = ({words, emoji = '🎉', side}) => {
  const frame = useCurrentFrame();
  const {fps, width, height, durationInFrames} = useVideoConfig();
  const out = presence(frame, fps, durationInFrames);
  const t = frame / fps;
  const longest = Math.max(...words.map((w) => w.length));
  const size = Math.min(170, Math.round(1250 / Math.max(4, longest)));
  const pop = spring({frame: frame - 3, fps, config: {damping: 9, stiffness: 170}});
  const fade = interpolate(frame, [durationInFrames - 12, durationInFrames - 1], [1, 0], {
    extrapolateLeft: 'clamp',
    extrapolateRight: 'clamp',
  });

  return (
    <AbsoluteFill>
      {/* Konfetti: einfache Ballistik, deterministisch per random(seed) */}
      <svg width={width} height={height} style={{position: 'absolute', opacity: fade}}>
        {Array.from({length: PIECES}).map((_, i) => {
          const fromLeft = i % 2 === 0;
          const delay = random(`d${i}`) * 0.25;
          const tt = Math.max(0, t - delay);
          if (tt <= 0) return null;
          const spread = 0.12 + random(`a${i}`) * 0.6; // Winkel zur Senkrechten, nach innen
          const speed = 1500 + random(`s${i}`) * 1300;
          const vx = Math.sin(spread) * speed * (fromLeft ? 1 : -1);
          const vy = -Math.cos(spread) * speed;
          const drag = Math.exp(-1.6 * tt);
          const x0 = fromLeft ? 40 : width - 40;
          const x = x0 + (vx * (1 - drag)) / 1.6 + Math.sin(tt * 6 + i) * 20;
          const y = height + 20 + (vy * (1 - drag)) / 1.6 + 520 * tt * tt;
          const rot = (tt * (300 + random(`r${i}`) * 500) + i * 37) % 360;
          const w = 10 + random(`w${i}`) * 12;
          const color = ACCENTS[i % ACCENTS.length];
          return (
            <rect key={i} x={-w / 2} y={-w / 4} width={w} height={w / 2} fill={i % 7 === 0 ? '#FFD23F' : color}
              transform={`translate(${x} ${y}) rotate(${rot}) scale(1 ${Math.cos(tt * 9 + i)})`} />
          );
        })}
      </svg>
      <AbsoluteFill
        style={{
          justifyContent: 'center',
          alignItems: side === 'left' ? 'flex-start' : 'flex-end',
          padding: '0 110px',
          opacity: out,
        }}
      >
        <div style={{display: 'flex', flexDirection: 'column', alignItems: side === 'left' ? 'flex-start' : 'flex-end'}}>
          <div style={{fontSize: 130, transform: `scale(${pop}) rotate(${interpolate(pop, [0, 1], [-25, 0])}deg)`}}>{emoji}</div>
          {words.map((w, i) => {
            const s = spring({frame: frame - 6 - i * 4, fps, config: {damping: 10, stiffness: 190}});
            return (
              <div key={i} style={{
                fontFamily: FONT, fontWeight: 900, fontSize: size, lineHeight: 0.95, letterSpacing: -2,
                color: i === words.length - 1 ? ACCENT : 'white', textTransform: 'uppercase',
                transform: `translateY(${interpolate(s, [0, 1], [70, 0])}px) scale(${interpolate(s, [0, 1], [0.6, 1])})`,
                opacity: s, textShadow: '0 6px 30px rgba(0,0,0,0.55), 0 2px 4px rgba(0,0,0,0.6)',
              }}>{w}</div>
            );
          })}
        </div>
      </AbsoluteFill>
    </AbsoluteFill>
  );
};
