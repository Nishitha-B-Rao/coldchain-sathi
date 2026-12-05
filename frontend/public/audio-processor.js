class Pcm16CaptureProcessor extends AudioWorkletProcessor {
  constructor() {
    super();
    this.targetSampleRate = 16000;
    this.buffer = new Int16Array(1600); // 100ms chunk at 16kHz
    this.writeIndex = 0;
    this.resamplePhase = 0;
  }

  process(inputs) {
    const input = inputs[0];
    if (!input || !input[0] || input[0].length === 0) {
      return true;
    }

    const channel = input[0];
    const ratio = sampleRate / this.targetSampleRate;

    // Compute RMS level for animated UI waveform
    let sumSq = 0;
    for (let i = 0; i < channel.length; i++) {
      sumSq += channel[i] * channel[i];
    }
    const rms = Math.sqrt(sumSq / channel.length);

    if (Math.abs(ratio - 1.0) < 0.01) {
      for (let i = 0; i < channel.length; i++) {
        const clamped = Math.max(-1, Math.min(1, channel[i]));
        this.buffer[this.writeIndex++] = clamped < 0 ? clamped * 0x8000 : clamped * 0x7fff;
        if (this.writeIndex >= this.buffer.length) {
          this.flushChunk(rms);
        }
      }
    } else {
      // Linear downsampling from hardware sampleRate (e.g., 48kHz) -> 16kHz
      while (this.resamplePhase < channel.length) {
        const idx = Math.floor(this.resamplePhase);
        const sample = channel[Math.min(idx, channel.length - 1)];
        const clamped = Math.max(-1, Math.min(1, sample));
        this.buffer[this.writeIndex++] = clamped < 0 ? clamped * 0x8000 : clamped * 0x7fff;
        if (this.writeIndex >= this.buffer.length) {
          this.flushChunk(rms);
        }
        this.resamplePhase += ratio;
      }
      this.resamplePhase -= channel.length;
    }

    return true;
  }

  flushChunk(rms) {
    const out = this.buffer.slice(0, this.writeIndex);
    this.port.postMessage(
      {
        pcm16: out.buffer,
        rms,
      },
      [out.buffer]
    );
    this.writeIndex = 0;
  }
}

registerProcessor('pcm16-capture-processor', Pcm16CaptureProcessor);
