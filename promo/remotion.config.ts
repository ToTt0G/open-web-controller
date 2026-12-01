import { Config } from '@remotion/cli/config';

Config.setVideoImageFormat('jpeg');
Config.setJpegQuality(92);
Config.setChromiumOpenGlRenderer('swangle'); // software GL works headless everywhere; use 'angle' with a GPU
Config.setConcurrency(3);
