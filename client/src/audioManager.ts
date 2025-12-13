/**
 * AudioManager: Handles microphone input, streaming, and audio playback
 */

const TARGET_SAMPLE_RATE = 16000;

const PCM_RECORDER_WORKLET_SOURCE = `
class PCMRecorderWorklet extends AudioWorkletProcessor {
  constructor(options) {
    super();
    const opts = options?.processorOptions ?? {};
    this._threshold = typeof opts.silenceThreshold === 'number' ? opts.silenceThreshold : 0.003;
    this._keepAliveMs = typeof opts.keepAliveMs === 'number' ? opts.keepAliveMs : 1200;
    this._targetRate = typeof opts.targetSampleRate === 'number' ? opts.targetSampleRate : sampleRate;
    this._lastEmitMs = 0;
  }

  _downsample(channel) {
    const srcRate = sampleRate;
    const dstRate = this._targetRate || srcRate;
    if (dstRate >= srcRate) {
      return channel;
    }
    const ratio = srcRate / dstRate;
    const newLength = Math.max(1, Math.floor(channel.length / ratio));
    const result = new Float32Array(newLength);
    for (let i = 0; i < newLength; i++) {
      const start = Math.floor(i * ratio);
      const end = Math.min(channel.length, Math.floor((i + 1) * ratio));
      let sum = 0;
      let count = 0;
      for (let j = start; j < end; j++) {
        sum += channel[j];
        count++;
      }
      if (count === 0) {
        result[i] = channel[Math.min(channel.length - 1, start)];
      } else {
        result[i] = sum / count;
      }
    }
    return result;
  }

  process(inputs) {
    const input = inputs[0];
    if (!input || input.length === 0) {
      return true;
    }

    const channel = input[0];
    if (!channel || channel.length === 0) {
      return true;
    }

    let sumSquares = 0;
    for (let i = 0; i < channel.length; i++) {
      const sample = channel[i];
      sumSquares += sample * sample;
    }
    const rms = Math.sqrt(sumSquares / channel.length);
    const nowMs = (currentFrame / sampleRate) * 1000;
    if (rms < this._threshold) {
      if (this._lastEmitMs !== 0 && nowMs - this._lastEmitMs < this._keepAliveMs) {
        return true;
      }
    }

    this._lastEmitMs = nowMs;

    const downsampled = this._downsample(channel);
    const buffer = new ArrayBuffer(downsampled.length * 2);
    const view = new Int16Array(buffer);
    for (let i = 0; i < downsampled.length; i++) {
      const s = Math.max(-1, Math.min(1, downsampled[i]));
      view[i] = s < 0 ? s * 0x8000 : s * 0x7fff;
    }

    this.port.postMessage(buffer, [buffer]);
    return true;
  }
}

registerProcessor('pcm-recorder', PCMRecorderWorklet);
`;

let recorderWorkletModuleUrl: string | null = null;

const SILENCE_RMS_THRESHOLD = 0.003;
const SILENCE_KEEPALIVE_MS = 1200;

export type AudioManagerCallbacks = {
  onAudioData: (data: ArrayBuffer) => void;
  onError: (error: Error) => void;
  onStreamAvailable?: (stream: MediaStream | null) => void;
};

export class AudioManager {
  private mediaStream: MediaStream | null = null;
  private audioContext: AudioContext | null = null;
  private workletNode: AudioWorkletNode | null = null;
  private recorderSource: MediaStreamAudioSourceNode | null = null;
  private recorderSink: GainNode | null = null;
  private callbacks: AudioManagerCallbacks;
  
  // Playback queue
  private audioQueue: Blob[] = [];
  private isPlaying = false;
  private playbackStateCallback: ((isPlaying: boolean) => void) | null = null;
  private currentAudio: HTMLAudioElement | null = null;
  private playbackEnabled = true;
  private remoteAudioElement: HTMLAudioElement | null = null;
  private isRemotePlaying = false;

  constructor(callbacks: AudioManagerCallbacks) {
    this.callbacks = callbacks;
  }

  /**
   * Request microphone access and start streaming
   */
  async startRecording(): Promise<void> {
    try {
      this.mediaStream = await navigator.mediaDevices.getUserMedia({
        audio: {
          echoCancellation: true,
          noiseSuppression: true,
          autoGainControl: true,
          sampleRate: 16000,
        }
      });

      this.callbacks.onStreamAvailable?.(this.mediaStream);

      this.audioContext = new AudioContext({ sampleRate: 16000 });
      const source = this.audioContext.createMediaStreamSource(this.mediaStream);
      const recorderNode = await this.createRecorderNode(this.audioContext);

      recorderNode.port.onmessage = (event) => {
        const buffer = event.data as ArrayBuffer;
        this.callbacks.onAudioData(buffer);
      };

      const silentSink = this.audioContext.createGain();
      silentSink.gain.value = 0;

      source.connect(recorderNode);
      recorderNode.connect(silentSink);
      silentSink.connect(this.audioContext.destination);

      this.recorderSource = source;
      this.workletNode = recorderNode;
      this.recorderSink = silentSink;
      
    } catch (error) {
      this.stopRecording();
      this.callbacks.onError(error as Error);
      throw error;
    }
  }

  /**
   * Stop recording and release microphone
   */
  stopRecording(): void {
    if (this.workletNode) {
      this.workletNode.port.onmessage = null;
      this.workletNode.disconnect();
      this.workletNode = null;
    }

    if (this.recorderSource) {
      this.recorderSource.disconnect();
      this.recorderSource = null;
    }

    if (this.recorderSink) {
      this.recorderSink.disconnect();
      this.recorderSink = null;
    }
    
    if (this.audioContext) {
      this.audioContext.close();
      this.audioContext = null;
    }
    
    if (this.mediaStream) {
      this.mediaStream.getTracks().forEach(track => track.stop());
      this.mediaStream = null;
    }

    this.callbacks.onStreamAvailable?.(null);
  }

  /**
   * Add audio blob to playback queue
   */
  queueAudio(audioBlob: Blob): void {
    if (!this.playbackEnabled) {
      return;
    }
    this.audioQueue.push(audioBlob);
    if (!this.isPlaying) {
      this.playNext();
    }
  }

  /**
   * Play next audio in queue
   */
  private async playNext(): Promise<void> {
    if (!this.playbackEnabled) {
      this.audioQueue = [];
      this.isPlaying = false;
      this.playbackStateCallback?.(false);
      return;
    }
    if (this.audioQueue.length === 0) {
      this.isPlaying = false;
      this.playbackStateCallback?.(false);
      return;
    }

    this.isPlaying = true;
    this.playbackStateCallback?.(true);

    const audioBlob = this.audioQueue.shift()!;
    const audioUrl = URL.createObjectURL(audioBlob);
    const audio = new Audio(audioUrl);
    this.currentAudio = audio;

    audio.onended = () => {
      URL.revokeObjectURL(audioUrl);
      this.currentAudio = null;
      this.playNext();
    };

    audio.onerror = () => {
      URL.revokeObjectURL(audioUrl);
      console.error('Audio playback error');
      this.currentAudio = null;
      this.playNext();
    };

    try {
      await audio.play();
    } catch (error) {
      console.error('Failed to play audio:', error);
      URL.revokeObjectURL(audioUrl);
      this.currentAudio = null;
      this.playNext();
    }
  }

  /**
   * Set callback for playback state changes
   */
  onPlaybackStateChange(callback: (isPlaying: boolean) => void): void {
    this.playbackStateCallback = callback;
  }

  /**
   * Check if currently playing audio
   */
  isPlayingAudio(): boolean {
    return this.isPlaying || this.isRemotePlaying;
  }

  /**
   * Clear audio queue
   */
  clearQueue(): void {
    this.audioQueue = [];
    if (this.currentAudio) {
      this.currentAudio.pause();
      this.currentAudio.currentTime = 0;
      this.currentAudio = null;
    }
    this.isPlaying = false;
    this.playbackStateCallback?.(false);
  }

  setRemoteStream(stream: MediaStream | null): void {
    if (!stream) {
      this.stopRemoteAudioElement();
      this.isRemotePlaying = false;
      this.playbackStateCallback?.(this.isPlaying);
      return;
    }

    const audioEl = this.ensureRemoteAudioElement();
    audioEl.srcObject = stream;
    audioEl.muted = !this.playbackEnabled;
    if (this.playbackEnabled) {
      void audioEl.play().catch((error) => {
        console.warn('Remote audio playback blocked', error);
      });
    }
  }

  cancelPlayback(): void {
    this.clearQueue();
  }

  setPlaybackEnabled(enabled: boolean): void {
    this.playbackEnabled = enabled;
    if (!enabled) {
      this.clearQueue();
      if (this.remoteAudioElement) {
        this.remoteAudioElement.muted = true;
      }
    }
    if (enabled && this.remoteAudioElement) {
      this.remoteAudioElement.muted = false;
      void this.remoteAudioElement.play().catch(() => undefined);
    }
  }

  isPlaybackEnabled(): boolean {
    return this.playbackEnabled;
  }

  async playActivationTone(): Promise<void> {
    try {
      const toneContext = new AudioContext();
      const oscillator = toneContext.createOscillator();
      const gain = toneContext.createGain();
      oscillator.type = 'sine';
      oscillator.frequency.value = 880;
      gain.gain.setValueAtTime(0.0001, toneContext.currentTime);
      gain.gain.exponentialRampToValueAtTime(0.2, toneContext.currentTime + 0.01);
      gain.gain.exponentialRampToValueAtTime(0.0001, toneContext.currentTime + 0.2);
      oscillator.connect(gain).connect(toneContext.destination);
      await toneContext.resume().catch(() => undefined);
      oscillator.start();
      oscillator.stop(toneContext.currentTime + 0.2);
      await new Promise<void>((resolve) => {
        oscillator.onended = () => {
          toneContext.close().catch(() => undefined);
          resolve();
        };
      });
    } catch (error) {
      console.warn('Activation tone failed', error);
    }
  }

  private ensureRemoteAudioElement(): HTMLAudioElement {
    if (!this.remoteAudioElement) {
      const audio = new Audio();
      audio.autoplay = false;
      audio.setAttribute('playsinline', 'true');
      audio.preload = 'auto';
      audio.onplaying = () => {
        this.isRemotePlaying = true;
        this.playbackStateCallback?.(true);
      };
      const handlePause = () => {
        if (!audio.paused && !audio.ended) {
          return;
        }
        this.isRemotePlaying = false;
        if (!this.isPlaying) {
          this.playbackStateCallback?.(false);
        }
      };
      audio.onpause = handlePause;
      audio.onended = handlePause;
      this.remoteAudioElement = audio;
    }
    return this.remoteAudioElement;
  }

  private stopRemoteAudioElement(): void {
    if (this.remoteAudioElement) {
      this.remoteAudioElement.pause();
      this.remoteAudioElement.srcObject = null;
      this.remoteAudioElement = null;
    }
  }

  private async createRecorderNode(context: AudioContext): Promise<AudioWorkletNode> {
    await ensureRecorderWorklet(context);

    return new AudioWorkletNode(context, 'pcm-recorder', {
      numberOfInputs: 1,
      numberOfOutputs: 1,
      outputChannelCount: [1],
      processorOptions: {
        silenceThreshold: SILENCE_RMS_THRESHOLD,
        keepAliveMs: SILENCE_KEEPALIVE_MS,
          targetSampleRate: TARGET_SAMPLE_RATE,
      },
    });
  }
}

async function ensureRecorderWorklet(context: AudioContext): Promise<void> {
  if (!context.audioWorklet) {
    throw new Error('AudioWorklet is not supported in this browser.');
  }

  if (!recorderWorkletModuleUrl) {
    const blob = new Blob([PCM_RECORDER_WORKLET_SOURCE], { type: 'text/javascript' });
    recorderWorkletModuleUrl = URL.createObjectURL(blob);
  }

  await context.audioWorklet.addModule(recorderWorkletModuleUrl);
}
