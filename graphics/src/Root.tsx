import {Composition, CalculateMetadataFunction} from 'remotion';
import {KineticText, KineticTextProps} from './KineticText';
import {ListCard, ListCardProps} from './ListCard';
import {BadgeCard, BadgeCardProps} from './BadgeCard';
import {MapCard, MapCardProps} from './MapCard';
import {ImageCard, ImageCardProps} from './ImageCard';
import {Celebration, CelebrationProps} from './Celebration';
import {StatCard, StatCardProps} from './StatCard';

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
    <Composition
      id="MapCard"
      component={MapCard}
      width={1920}
      height={1080}
      fps={FPS}
      durationInFrames={180}
      calculateMetadata={byDuration as never}
      defaultProps={{
        duration: 6,
        title: 'Heute geht es nach',
        from: {name: 'Fulda', lat: 50.5558, lon: 9.6808},
        to: {name: 'Köln', lat: 50.9413, lon: 6.9583},
        pins: [
          {name: 'Dom', lat: 50.9413, lon: 6.9583, icon: '⛪'},
          {name: 'EVO Land', lat: 50.9385, lon: 6.9395, icon: '🏋️'},
          {name: 'Nhas City Chicken', lat: 50.9335, lon: 6.946, icon: '🍗'},
        ],
        side: 'right',
      } as MapCardProps}
    />
    <Composition
      id="ImageCard"
      component={ImageCard}
      width={1920}
      height={1080}
      fps={FPS}
      durationInFrames={90}
      calculateMetadata={byDuration as never}
      defaultProps={{duration: 3, src: 'assets/beispiel.png', caption: 'Crispy Chicken', sublabel: 'Nhas', side: 'right'} as ImageCardProps}
    />
    <Composition
      id="Celebration"
      component={Celebration}
      width={1920}
      height={1080}
      fps={FPS}
      durationInFrames={90}
      calculateMetadata={byDuration as never}
      defaultProps={{duration: 3, words: ['ANGEKOMMEN!'], emoji: '🎉', side: 'right'} as CelebrationProps}
    />
    <Composition
      id="StatCard"
      component={StatCard}
      width={1920}
      height={1080}
      fps={FPS}
      durationInFrames={150}
      calculateMetadata={byDuration as never}
      defaultProps={{duration: 5, title: '100 kg Bankdrücken', value: '< 1 %', label: 'der Menschen weltweit schaffen das', note: 'Schätzung, keine offizielle Statistik', highlight: 1, side: 'right'} as StatCardProps}
    />
  </>
);
