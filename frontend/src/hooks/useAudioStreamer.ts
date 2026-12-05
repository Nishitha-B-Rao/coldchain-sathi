import { useCallback, useEffect, useRef, useState } from 'react';

function arrayBufferToBase64(buffer: ArrayBuffer): string {
  const bytes = new Uint8Array(buffer);
  let binary = '';
  const chunkSize = 0x8000;
  for (let i = 0; i < bytes.length; i += chunkSize) {
    binary += String.fromCharCode(...bytes.subarray(i, i + chunkSize));
  }
  return btoa(binary);
}

function base64ToInt16Array(b64: string): Int16Array {
  const binary = atob(b64);
  const len = binary.length - (binary.length % 2);
  const bytes = new Uint8Array(len);
  for (let i = 0; i < len; i++) {
    bytes[i] = binary.charCodeAt(i);
  }
  return new Int16Array(bytes.buffer);
}

interface UseAudioStreamerOptions {
  onAudioChunkBase64: (b64Pcm16: string) => void;
}

export function useAudioStreamer({ onAudioChunkBase64 }: UseAudioStreamerOptions) {
  const [isMicOn, setIsMicOn] = useState(false);
  const [micLevel, setMicLevel] = useState(0);
  const [isAgentSpeaking, setIsAgentSpeaking] = useState(false);
  const [micError, setMicError] = useState<string | null>(null);

  const captureCtxRef = useRef<AudioContext | null>(null);
  const mediaStreamRef = useRef<MediaStream | null>(null);
  const workletNodeRef = useRef<AudioWorkletNode | null>(null);

  const playbackCtxRef = useRef<AudioContext | null>(null);
  const nextPlayTimeRef = useRef<number>(0);
  const activeSourcesRef = useRef<Set<AudioBufferSourceNode>>(new Set());
  const chunkCallbackRef = useRef(onAudioChunkBase64);
  chunkCallbackRef.current = onAudioChunkBase64;

  const ensurePlaybackContext = useCallback(() => {
    if (!playbackCtxRef.current || playbackCtxRef.current.state === 'closed') {
      playbackCtxRef.current = new AudioContext({ sampleRate: 24000 });
      nextPlayTimeRef.current = 0;
    }
    if (playbackCtxRef.current.state === 'suspended') {
      playbackCtxRef.current.resume().catch(() => {});
    }
    return playbackCtxRef.current;
  }, []);

  /** Immediately halts and clears queued model audio upon mid-sentence barge-in (`interrupted` event). */
  const flushPlayback = useCallback(() => {
    for (const src of activeSourcesRef.current) {
      try {
        src.stop();
        src.disconnect();
      } catch {
        // Ignore already stopped sources
      }
    }
    activeSourcesRef.current.clear();
    if (playbackCtxRef.current) {
      nextPlayTimeRef.current = playbackCtxRef.current.currentTime;
    }
    setIsAgentSpeaking(false);
  }, []);

  const enqueuePcm24kBase64 = useCallback(
    (b64Data: string, mimeType = 'audio/pcm;rate=24000') => {
      const ctx = ensurePlaybackContext();
      const rateMatch = mimeType.match(/rate=(\d+)/);
      const sampleRate = rateMatch ? parseInt(rateMatch[1], 10) : 24000;

      const pcm16 = base64ToInt16Array(b64Data);
      if (pcm16.length === 0) return;

      const float32 = new Float32Array(pcm16.length);
      for (let i = 0; i < pcm16.length; i++) {
        float32[i] = pcm16[i] / 32768.0;
      }

      const audioBuffer = ctx.createBuffer(1, float32.length, sampleRate);
      audioBuffer.getChannelData(0).set(float32);

      const source = ctx.createBufferSource();
      source.buffer = audioBuffer;
      source.connect(ctx.destination);

      const now = ctx.currentTime;
      const startAt = Math.max(now + 0.015, nextPlayTimeRef.current);
      source.start(startAt);
      nextPlayTimeRef.current = startAt + audioBuffer.duration;

      activeSourcesRef.current.add(source);
      setIsAgentSpeaking(true);

      source.onended = () => {
        activeSourcesRef.current.delete(source);
        if (activeSourcesRef.current.size === 0) {
          setIsAgentSpeaking(false);
        }
      };
    },
    [ensurePlaybackContext]
  );

  const stopMic = useCallback(() => {
    if (workletNodeRef.current) {
      workletNodeRef.current.disconnect();
      workletNodeRef.current = null;
    }
    if (mediaStreamRef.current) {
      mediaStreamRef.current.getTracks().forEach((t) => t.stop());
      mediaStreamRef.current = null;
    }
    if (captureCtxRef.current) {
      captureCtxRef.current.close().catch(() => {});
      captureCtxRef.current = null;
    }
    setIsMicOn(false);
    setMicLevel(0);
  }, []);

  const startMic = useCallback(async () => {
    setMicError(null);
    ensurePlaybackContext();

    try {
      const stream = await navigator.mediaDevices.getUserMedia({
        audio: {
          channelCount: 1,
          sampleRate: 16000,
          noiseSuppression: true,
          echoCancellation: true,
          autoGainControl: true,
        },
      });

      const ctx = new AudioContext({ sampleRate: 16000 });
      await ctx.audioWorklet.addModule('/audio-processor.js');

      const source = ctx.createMediaStreamSource(stream);
      const workletNode = new AudioWorkletNode(ctx, 'pcm16-capture-processor');

      workletNode.port.onmessage = (ev: MessageEvent<{ pcm16: ArrayBuffer; rms: number }>) => {
        const { pcm16, rms } = ev.data;
        setMicLevel(Math.min(1, rms * 7.5));
        chunkCallbackRef.current(arrayBufferToBase64(pcm16));
      };

      source.connect(workletNode);
      captureCtxRef.current = ctx;
      mediaStreamRef.current = stream;
      workletNodeRef.current = workletNode;
      setIsMicOn(true);
    } catch (err) {
      const message = err instanceof Error ? err.message : 'Microphone permission denied';
      setMicError(message);
      setIsMicOn(false);
    }
  }, [ensurePlaybackContext]);

  useEffect(() => {
    return () => {
      stopMic();
      if (playbackCtxRef.current) {
        playbackCtxRef.current.close().catch(() => {});
      }
    };
  }, [stopMic]);

  return {
    isMicOn,
    micLevel,
    isAgentSpeaking,
    micError,
    startMic,
    stopMic,
    enqueuePcm24kBase64,
    flushPlayback,
  };
}
