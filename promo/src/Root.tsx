import React from 'react';
import { Composition } from 'remotion';
import { FPS } from './anim';
import { Promo, PROMO_FRAMES } from './Promo';
import './theme';

export const Root: React.FC = () => (
  <>
    <Composition id="Promo" component={Promo} durationInFrames={PROMO_FRAMES} fps={FPS} width={1920} height={1080} />
  </>
);
