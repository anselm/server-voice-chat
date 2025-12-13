/*
 * AudioWorklet processor that converts Float32 microphone frames to PCM16
 * and emits them to the main thread while applying simple silence gating.
 */

/* eslint-disable @typescript-eslint/no-explicit-any */

declare const currentFrame: number;
declare const sampleRate: number;

declare abstract class AudioWorkletProcessor {
  readonly port: MessagePort;
  constructor(options?: { processorOptions?: unknown });
  abstract process(
    inputs: Float32Array[][],
    outputs: Float32Array[][],
    parameters: Record<string, Float32Array>,
  ): boolean;
}

declare function registerProcessor(
  name: string,
  processorCtor: typeof AudioWorkletProcessor,
): void;

type RecorderOptions = {
  silenceThreshold?: number;
  keepAliveMs?: number;
};

type ProcessorInit = {
  processorOptions?: RecorderOptions;
};

class PCMRecorderWorklet extends AudioWorkletProcessor {
  private readonly silenceThreshold: number;
  private readonly keepAliveMs: number;
  private lastEmitMs = 0;

  constructor(init?: ProcessorInit) {
    super();
    const options = init?.processorOptions ?? {};
    this.silenceThreshold = typeof options.silenceThreshold === 'number'
      ? options.silenceThreshold
      : 0.003;
    this.keepAliveMs = typeof options.keepAliveMs === 'number'
      ? options.keepAliveMs
      : 1200;
  }

  process(inputs: Float32Array[][]): boolean {
    const input = inputs[0];
    if (!input || input.length === 0) {
      return true;
    }

    const channelData = input[0];
    if (!channelData || channelData.length === 0) {
      return true;
    }

    let sumSquares = 0;
    for (let i = 0; i < channelData.length; i++) {
      const sample = channelData[i];
      sumSquares += sample * sample;
    }
    const rms = Math.sqrt(sumSquares / channelData.length);
    const nowMs = (currentFrame / sampleRate) * 1000;
    if (rms < this.silenceThreshold) {
      if (this.lastEmitMs !== 0 && nowMs - this.lastEmitMs < this.keepAliveMs) {
        return true;
      }
    }

    this.lastEmitMs = nowMs;

    const pcmBuffer = new ArrayBuffer(channelData.length * 2);
    const pcmView = new Int16Array(pcmBuffer);
    for (let i = 0; i < channelData.length; i++) {
      const s = Math.max(-1, Math.min(1, channelData[i]));
      pcmView[i] = s < 0 ? s * 0x8000 : s * 0x7fff;
    }

    this.port.postMessage(pcmBuffer, [pcmBuffer]);
    return true;
  }
}

registerProcessor('pcm-recorder', PCMRecorderWorklet);

export {};
