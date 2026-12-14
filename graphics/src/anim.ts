import {interpolate, spring} from 'remotion';

/** Ein-/Ausblend-Faktor (0..1) mit Feder-Eingang und weichem Ausgang. */
export const presence = (frame: number, fps: number, total: number, delay = 0) => {
  const enter = spring({frame: frame - delay, fps, config: {damping: 14, stiffness: 160, mass: 0.8}});
  const exit = interpolate(frame, [total - 9, total - 1], [1, 0], {
    extrapolateLeft: 'clamp',
    extrapolateRight: 'clamp',
  });
  return Math.min(enter, exit);
};
