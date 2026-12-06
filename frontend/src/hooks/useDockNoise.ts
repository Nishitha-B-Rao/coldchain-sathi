import { useCallback, useEffect, useRef, useState } from 'react';

/**
 * Generates subtle, realistic loading-dock ambient audio (low-frequency diesel reefer hum + hub ventilation)
 * so judges can benchmark WebRTC noise suppression + Gemini semantic VAD in real time.
 */
export function useDockNoise() {
  const [isNoiseActive, setIsNoiseActive] = useState(false);
  const ctxRef = useRef<AudioContext | null>(null);
  const masterGainRef = useRef<GainNode | null>(null);

  const stopNoise = useCallback(() => {
    if (ctxRef.current) {
      ctxRef.current.close().catch(() => {});
      ctxRef.current = null;
      masterGainRef.current = null;
    }
    setIsNoiseActive(false);
  }, []);

  const toggleNoise = useCallback(() => {
    if (ctxRef.current) {
      stopNoise();
      return;
    }

    const ctx = new AudioContext();
    const masterGain = ctx.createGain();
    masterGain.gain.value = 0.016; // Audible dock ambiance without bleeding into laptop mic VAD
    masterGain.connect(ctx.destination);

    // 1. Filtered brownian/pink ventilation & hub rumble
    const bufferSize = ctx.sampleRate * 3;
    const noiseBuffer = ctx.createBuffer(1, bufferSize, ctx.sampleRate);
    const data = noiseBuffer.getChannelData(0);
    let lastOut = 0;
    for (let i = 0; i < bufferSize; i++) {
      const white = Math.random() * 2 - 1;
      data[i] = (lastOut + 0.03 * white) / 1.03;
      lastOut = data[i];
      data[i] *= 2.8;
    }

    const whiteSource = ctx.createBufferSource();
    whiteSource.buffer = noiseBuffer;
    whiteSource.loop = true;

    const bandpass = ctx.createBiquadFilter();
    bandpass.type = 'lowpass';
    bandpass.frequency.value = 340;
    whiteSource.connect(bandpass);
    bandpass.connect(masterGain);
    whiteSource.start();

    // 2. Reefer compressor 58Hz idle thrum
    const osc = ctx.createOscillator();
    osc.type = 'sawtooth';
    osc.frequency.value = 58;
    const oscFilter = ctx.createBiquadFilter();
    oscFilter.type = 'lowpass';
    oscFilter.frequency.value = 110;
    const oscGain = ctx.createGain();
    oscGain.gain.value = 0.25;
    osc.connect(oscFilter);
    oscFilter.connect(oscGain);
    oscGain.connect(masterGain);
    osc.start();

    ctxRef.current = ctx;
    masterGainRef.current = masterGain;
    setIsNoiseActive(true);
  }, [stopNoise]);

  useEffect(() => {
    return () => {
      if (ctxRef.current) {
        ctxRef.current.close().catch(() => {});
      }
    };
  }, []);

  return { isNoiseActive, toggleNoise, stopNoise };
}
