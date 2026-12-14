import {Config} from '@remotion/cli/config';

// Transparente Overlays: ProRes 4444 mit Alpha-Kanal
Config.setCodec('prores');
Config.setProResProfile('4444');
Config.setPixelFormat('yuva444p10le');
Config.setVideoImageFormat('png');
Config.setOverwriteOutput(true);
