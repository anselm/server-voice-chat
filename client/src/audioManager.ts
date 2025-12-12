/**
 * AudioManager: Handles microphone input, streaming, and audio playback
 */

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
  private callbacks: AudioManagerCallbacks;
  private lastAudioPacketTime = 0;
  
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
      
      // Use ScriptProcessorNode for simplicity (deprecated but widely supported)
      // For production, consider AudioWorklet
      const bufferSize = 4096;
      const processor = this.audioContext.createScriptProcessor(bufferSize, 1, 1);
      
      processor.onaudioprocess = (e) => {
        const inputData = e.inputBuffer.getChannelData(0);
        let sumSquares = 0;
        for (let i = 0; i < inputData.length; i++) {
          const sample = inputData[i];
          sumSquares += sample * sample;
        }
        const rms = Math.sqrt(sumSquares / inputData.length);
        const now = performance.now();
        const isSilent = rms < SILENCE_RMS_THRESHOLD;
        if (isSilent && this.lastAudioPacketTime !== 0 && now - this.lastAudioPacketTime < SILENCE_KEEPALIVE_MS) {
          return;
        }
        this.lastAudioPacketTime = now;

        // Convert Float32 to Int16
        const int16Data = new Int16Array(inputData.length);
        for (let i = 0; i < inputData.length; i++) {
          const s = Math.max(-1, Math.min(1, inputData[i]));
          int16Data[i] = s < 0 ? s * 0x8000 : s * 0x7FFF;
        }
        this.callbacks.onAudioData(int16Data.buffer);
      };

      source.connect(processor);
      processor.connect(this.audioContext.destination);
      
      this.workletNode = processor as any; // Store for cleanup
      
    } catch (error) {
      this.callbacks.onError(error as Error);
      throw error;
    }
  }

  /**
   * Stop recording and release microphone
   */
  stopRecording(): void {
    if (this.workletNode) {
      this.workletNode.disconnect();
      this.workletNode = null;
    }
    
    if (this.audioContext) {
      this.audioContext.close();
      this.audioContext = null;
    }
    
    if (this.mediaStream) {
      this.mediaStream.getTracks().forEach(track => track.stop());
      this.mediaStream = null;
    }

    this.lastAudioPacketTime = 0;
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
}
