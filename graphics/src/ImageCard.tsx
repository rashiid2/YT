import {AbsoluteFill, Img, interpolate, spring, staticFile, useCurrentFrame, useVideoConfig} from 'remotion';
import {ACCENT, FONT, INK, glass} from './theme';
import {presence} from './anim';

export type ImageCardProps = {
  duration: number;
  src: string; // Pfad relativ zu graphics/public (Python kopiert Bilder nach public/assets/)
  caption?: string;
  sublabel?: string;
  side: 'left' | 'right';
  tilt?: number; // Grad
};

/** Bildkarte neben dem Kopf: springt leicht gedreht rein, Bild zoomt langsam (Ken Burns). */
export const ImageCard: React.FC<ImageCardProps> = ({src, caption, sublabel, side, tilt}) => {
  const frame = useCurrentFrame();
  const {fps, durationInFrames} = useVideoConfig();
  const p = presence(frame, fps, durationInFrames);
  const pop = spring({frame, fps, config: {damping: 11, stiffness: 170}});
  const angle = tilt ?? (side === 'left' ? -4 : 4);
  const kb = interpolate(frame, [0, durationInFrames], [1.0, 1.12]);
  const flash = interpolate(frame, [2, 5, 10], [0, 0.85, 0], {extrapolateLeft: 'clamp', extrapolateRight: 'clamp'});
  return (
    <AbsoluteFill style={{justifyContent: 'center', alignItems: side === 'left' ? 'flex-start' : 'flex-end', padding: '0 120px'}}>
      <div
        style={{
          ...glass,
          width: 560,
          padding: 16,
          paddingBottom: caption ? 18 : 16,
          opacity: p,
          transform: `rotate(${interpolate(pop, [0, 1], [angle * 3, angle])}deg) scale(${interpolate(pop, [0, 1], [0.6, 1])})`,
          fontFamily: FONT,
        }}
      >
        <div style={{width: '100%', aspectRatio: '1 / 1', borderRadius: 18, overflow: 'hidden', position: 'relative'}}>
          <Img src={staticFile(src)} style={{width: '100%', height: '100%', objectFit: 'cover', transform: `scale(${kb})`}} />
          <div style={{position: 'absolute', inset: 0, background: 'white', opacity: flash}} />
        </div>
        {caption ? (
          <div style={{display: 'flex', alignItems: 'baseline', justifyContent: 'space-between', padding: '14px 6px 0'}}>
            <div style={{fontSize: 34, fontWeight: 900, color: INK}}>{caption}</div>
            {sublabel ? (
              <div style={{fontSize: 18, fontWeight: 800, letterSpacing: 2, color: ACCENT, textTransform: 'uppercase'}}>{sublabel}</div>
            ) : null}
          </div>
        ) : null}
      </div>
    </AbsoluteFill>
  );
};
