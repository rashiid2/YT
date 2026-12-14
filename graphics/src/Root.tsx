import {Composition, CalculateMetadataFunction} from 'remotion';
import {KineticText, KineticTextProps} from './KineticText';
import {ListCard, ListCardProps} from './ListCard';
import {BadgeCard, BadgeCardProps} from './BadgeCard';

const FPS = 30;

// Dauer kommt aus den Props (Sekunden), damit Python jede Grafik passend zur Sprache rendern kann
const byDuration: CalculateMetadataFunction<{duration: number}> = ({props}) => ({
  durationInFrames: Math.max(15, Math.round(props.duration * FPS)),
});

export const Root: React.FC = () => (
  <>
    <Composition
      id="KineticText"
      component={KineticText}
      width={1920}
      height={1080}
      fps={FPS}
      durationInFrames={60}
      calculateMetadata={byDuration as never}
      defaultProps={{duration: 2, words: ['ICH', 'FREU', 'MICH', 'SCHON'], accent: 3, side: 'right'} as KineticTextProps}
    />
    <Composition
      id="ListCard"
      component={ListCard}
      width={1920}
      height={1080}
      fps={FPS}
      durationInFrames={120}
      calculateMetadata={byDuration as never}
      defaultProps={{
        duration: 4,
        title: 'Heute geplant',
        items: [
          {icon: '🏋️', text: 'Evoland – 8 Stunden Training'},
          {icon: '🍗', text: 'Nashville Chicken'},
          {icon: '🤝', text: 'Johara & Dennis treffen'},
        ],
        side: 'right',
      } as ListCardProps}
    />
    <Composition
      id="BadgeCard"
      component={BadgeCard}
      width={1920}
      height={1080}
      fps={FPS}
      durationInFrames={90}
      calculateMetadata={byDuration as never}
      defaultProps={{duration: 3, icon: '📍', label: 'Köln', sublabel: 'Evoland', side: 'left'} as BadgeCardProps}
    />
  </>
);
