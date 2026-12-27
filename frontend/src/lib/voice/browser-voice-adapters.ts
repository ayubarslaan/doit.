"use client";

import { audioLevelFromSamples } from "@/lib/companion/audio-reactivity";
import { emitCompanionEvent } from "@/lib/companion/events";
import type { MicrophoneHandle, PlaybackHandle } from "./autonomous-voice-controller";

const LEVEL_POLL_MS = 50;
const LEVEL_LOG_INTERVAL_MS = 1000;
const RECORDER_TIMESLICE_MS = 250;
const SUPPORTED_RECORDING_TYPES = [
  "audio/webm;codecs=opus",
  "audio/webm",
  "audio/mp4",
  "audio/ogg",
];

function logVoice(event: string, data?: Record<string, unknown>) {
  if (data) {
    console.info(`[doit:voice] ${event}`, data);
  } else {
    console.info(`[doit:voice] ${event}`);
  }
}

function selectMimeType(): string | undefined {
  if (typeof MediaRecorder === "undefined") return undefined;
  return SUPPORTED_RECORDING_TYPES.find((type) => MediaRecorder.isTypeSupported(type));
}

function createMediaRecorder(stream: MediaStream, mimeType: string | undefined): MediaRecorder {
  if (mimeType) {
    try {
      return new MediaRecorder(stream, { mimeType, audioBitsPerSecond: 32_000 });
    } catch (err) {
      logVoice("recorder_options_fallback", { mimeType, error: String(err) });
      try {
        return new MediaRecorder(stream, { mimeType });
      } catch (err2) {
        logVoice("recorder_mimetype_fallback", { mimeType, error: String(err2) });
      }
    }
  }
  return new MediaRecorder(stream);
}

function base64WavToBlobUrl(audioBase64: string): { url: string; size: number } {
  const binary = window.atob(audioBase64);
  const bytes = new Uint8Array(binary.length);
  for (let i = 0; i < binary.length; i += 1) {
    bytes[i] = binary.charCodeAt(i);
  }
  const blob = new Blob([bytes], { type: "audio/wav" });
  return { url: URL.createObjectURL(blob), size: blob.size };
}

/**
 * Browser microphone adapter with echo cancellation, noise suppression,
 * auto gain control, and interval-based RMS metering (resistant to rAF tab throttling).
 */
export async function openBrowserMicrophone(
  onAudioLevel?: (level: number) => void,
): Promise<MicrophoneHandle> {
  if (!navigator.mediaDevices?.getUserMedia || typeof MediaRecorder === "undefined") {
    throw new Error("Voice recording is not supported in this browser.");
  }

  // Create the AudioContext inside the user-gesture call stack before awaiting getUserMedia.
  const audioContext = new AudioContext();
  void audioContext.resume().catch(() => {});
  logVoice("mic_requesting_permission", { initialAudioContextState: audioContext.state });

  let stream: MediaStream;
  try {
    stream = await navigator.mediaDevices.getUserMedia({
      audio: {
        echoCancellation: true,
        noiseSuppression: true,
        autoGainControl: true,
        channelCount: 1,
      },
    });
  } catch (err) {
    void audioContext.close().catch(() => {});
    logVoice("mic_permission_error", {
      name: err instanceof Error ? err.name : "unknown",
      message: err instanceof Error ? err.message : String(err),
    });
    throw err;
  }

  const audioTrack = stream.getAudioTracks()[0];
  logVoice("mic_stream_active", {
    trackCount: stream.getAudioTracks().length,
    trackEnabled: audioTrack?.enabled ?? false,
    trackMuted: audioTrack?.muted ?? null,
    trackReadyState: audioTrack?.readyState ?? "none",
    settings: audioTrack?.getSettings?.() ?? null,
    sampleRate: audioContext.sampleRate,
    audioContextState: audioContext.state,
  });

  const source = audioContext.createMediaStreamSource(stream);
  const analyser = audioContext.createAnalyser();
  // 2048 samples (~42.7 ms at 48 kHz) covers nearly the entire 50 ms poll interval without gaps.
  analyser.fftSize = 2048;
  source.connect(analyser);
  await audioContext.resume().catch((err) => {
    logVoice("mic_audiocontext_resume_failed", { error: String(err) });
  });
  logVoice("mic_audiocontext_ready", {
    audioContextState: audioContext.state,
    fftSize: analyser.fftSize,
  });

  const samples = new Uint8Array(analyser.fftSize);
  const listeners = new Set<(level: number, nowMs: number) => void>();
  const unavailableListeners = new Set<() => void>();
  const handleTrackEnded = () => {
    if (disposed) return;
    logVoice("mic_track_ended");
    unavailableListeners.forEach((listener) => listener());
  };
  audioTrack?.addEventListener("ended", handleTrackEnded);
  let recorder: MediaRecorder | null = null;
  let chunks: Blob[] = [];
  let cancelled = false;
  let disposed = false;
  let lastLoggedAt = 0;
  let peakSinceLog = 0;

  const timer = window.setInterval(() => {
    if (disposed) return;
    if (audioContext.state === "suspended") {
      void audioContext.resume().catch(() => {});
    }
    analyser.getByteTimeDomainData(samples);
    const level = audioLevelFromSamples(samples);
    const nowMs = Date.now();
    if (level > peakSinceLog) peakSinceLog = level;
    if (nowMs - lastLoggedAt >= LEVEL_LOG_INTERVAL_MS) {
      logVoice("mic_rms", {
        level: Number(level.toFixed(4)),
        peak: Number(peakSinceLog.toFixed(4)),
        audioContextState: audioContext.state,
        trackMuted: audioTrack?.muted ?? null,
      });
      lastLoggedAt = nowMs;
      peakSinceLog = 0;
    }
    onAudioLevel?.(level);
    listeners.forEach((listener) => listener(level, nowMs));
  }, LEVEL_POLL_MS);

  const stopRecorderSilently = () => {
    if (recorder && recorder.state === "recording") {
      cancelled = true;
      recorder.stop();
    }
    recorder = null;
    chunks = [];
  };

  return {
    setEnabled(enabled: boolean) {
      logVoice("mic_set_enabled", { enabled });
      stream.getAudioTracks().forEach((track) => {
        track.enabled = enabled;
      });
    },

    startUtterance(onAudioReady: (blob: Blob) => void) {
      if (disposed) return;
      if (recorder && recorder.state === "recording") {
        stopRecorderSilently();
      }
      cancelled = false;
      chunks = [];
      const mimeType = selectMimeType();
      const nextRecorder = createMediaRecorder(stream, mimeType);
      recorder = nextRecorder;

      nextRecorder.ondataavailable = (event) => {
        if (event.data.size > 0) {
          chunks.push(event.data);
        }
      };

      nextRecorder.onerror = (event) => {
        logVoice("recorder_error", { error: String(event) });
      };

      nextRecorder.onstop = () => {
        const wasCancelled = cancelled;
        const recordedChunks = chunks;
        chunks = [];
        if (recorder === nextRecorder) recorder = null;
        if (disposed || wasCancelled) {
          logVoice("recorder_stopped_discarded", { disposed, wasCancelled });
          return;
        }
        const blob = new Blob(recordedChunks, {
          type: nextRecorder.mimeType || mimeType || "audio/webm",
        });
        logVoice("recorder_stopped", {
          chunkCount: recordedChunks.length,
          blobSize: blob.size,
          blobType: blob.type || "unknown",
        });
        onAudioReady(blob);
      };

      try {
        nextRecorder.start(RECORDER_TIMESLICE_MS);
        logVoice("recorder_started", {
          mimeType: nextRecorder.mimeType || mimeType || "default",
          state: nextRecorder.state,
          timesliceMs: RECORDER_TIMESLICE_MS,
        });
      } catch (err) {
        logVoice("recorder_start_error", { error: String(err) });
      }
    },

    finishUtterance() {
      if (recorder && recorder.state === "recording") {
        cancelled = false;
        logVoice("recorder_finishing", { chunkCount: chunks.length });
        recorder.stop();
      } else {
        logVoice("recorder_finish_skipped", { state: recorder?.state ?? "none" });
      }
    },

    cancelUtterance() {
      stopRecorderSilently();
    },

    onLevel(callback: (level: number, nowMs: number) => void) {
      listeners.add(callback);
      return () => {
        listeners.delete(callback);
      };
    },

    onUnavailable(callback: () => void) {
      unavailableListeners.add(callback);
      return () => {
        unavailableListeners.delete(callback);
      };
    },

    dispose() {
      if (disposed) return;
      disposed = true;
      logVoice("mic_disposed");
      window.clearInterval(timer);
      listeners.clear();
      unavailableListeners.clear();
      audioTrack?.removeEventListener("ended", handleTrackEnded);
      stopRecorderSilently();
      try {
        source.disconnect();
        analyser.disconnect();
      } catch {
        // Ignore disconnect errors on already-closed graphs.
      }
      stream.getTracks().forEach((track) => track.stop());
      void audioContext.close().catch(() => {});
    },
  };
}

interface QueuedSegment {
  audioBase64: string;
  onStart: () => void;
  onQueueDrained: () => void;
}

/**
 * Single-element audio playback queue unlocked on user gesture so autonomous
 * turns play back immediately without autoplay blocks or overlapping audio.
 */
export function createBrowserPlayback(): PlaybackHandle {
  const audio = new Audio();
  audio.preload = "auto";

  const queue: QueuedSegment[] = [];
  let playing = false;
  let streamDone = false;
  let lastDrainedCallback: (() => void) | null = null;
  let generation = 0;
  let disposed = false;
  let currentObjectUrl: string | null = null;

  // Optional analyser so the 3D purple orb pulses with DoIt's spoken voice.
  let audioContext: AudioContext | null = null;
  let analyser: AnalyserNode | null = null;
  let meterTimer: number | null = null;
  const samples = new Uint8Array(256);

  const revokeObjectUrl = () => {
    if (currentObjectUrl) {
      URL.revokeObjectURL(currentObjectUrl);
      currentObjectUrl = null;
    }
  };

  const ensureMeter = () => {
    if (audioContext || typeof AudioContext === "undefined") return;
    try {
      audioContext = new AudioContext();
      const source = audioContext.createMediaElementSource(audio);
      analyser = audioContext.createAnalyser();
      analyser.fftSize = 256;
      source.connect(analyser);
      analyser.connect(audioContext.destination);
      logVoice("playback_audiocontext_ready", { state: audioContext.state });
    } catch (err) {
      logVoice("playback_audiocontext_unavailable", { error: String(err) });
      audioContext = null;
      analyser = null;
    }
  };

  const stopMeter = () => {
    if (meterTimer !== null) {
      window.clearInterval(meterTimer);
      meterTimer = null;
    }
    emitCompanionEvent({ type: "AUDIO_LEVEL", level: 0 });
  };

  const startMeter = () => {
    if (!analyser || meterTimer !== null) return;
    meterTimer = window.setInterval(() => {
      if (!analyser || disposed) return;
      analyser.getByteTimeDomainData(samples);
      emitCompanionEvent({ type: "AUDIO_LEVEL", level: audioLevelFromSamples(samples) });
    }, LEVEL_POLL_MS);
  };

  const playNext = (expectedGen: number) => {
    if (disposed || expectedGen !== generation) return;
    revokeObjectUrl();
    const next = queue.shift();
    if (!next) {
      playing = false;
      stopMeter();
      if (streamDone && lastDrainedCallback) {
        const cb = lastDrainedCallback;
        lastDrainedCallback = null;
        cb();
      }
      return;
    }

    playing = true;
    lastDrainedCallback = next.onQueueDrained;

    let url: string;
    let size: number;
    try {
      ({ url, size } = base64WavToBlobUrl(next.audioBase64));
      currentObjectUrl = url;
    } catch (err) {
      logVoice("playback_decode_error", { error: String(err) });
      playNext(expectedGen);
      return;
    }

    logVoice("playback_segment_start", { blobSize: size, audioContextState: audioContext?.state ?? "none" });
    audio.src = url;

    audio.onplay = () => {
      if (disposed || expectedGen !== generation) return;
      logVoice("playback_playing", { audioContextState: audioContext?.state ?? "none" });
      void audioContext?.resume().catch(() => {});
      startMeter();
      next.onStart();
    };

    audio.onended = () => {
      if (disposed || expectedGen !== generation) return;
      logVoice("playback_segment_ended");
      playNext(expectedGen);
    };

    audio.onerror = () => {
      if (disposed || expectedGen !== generation) return;
      logVoice("playback_element_error", {
        code: audio.error?.code ?? null,
        message: audio.error?.message ?? "unknown",
      });
      playNext(expectedGen);
    };

    const startElement = () => {
      if (disposed || expectedGen !== generation) return;
      void audio.play().catch((err) => {
        if (disposed || expectedGen !== generation) return;
        logVoice("playback_play_rejected", {
          name: err instanceof Error ? err.name : "unknown",
          message: err instanceof Error ? err.message : String(err),
        });
        playNext(expectedGen);
      });
    };

    if (audioContext && audioContext.state === "suspended") {
      // Ensure AudioContext is running before play(), otherwise createMediaElementSource outputs silence.
      void audioContext.resume().then(startElement).catch((err) => {
        logVoice("playback_resume_failed", { error: String(err) });
        startElement();
      });
    } else {
      startElement();
    }
  };

  return {
    unlock() {
      ensureMeter();
      void audioContext?.resume().catch(() => {});
    },

    enqueue(audioBase64: string, onStart: () => void, onQueueDrained: () => void) {
      if (disposed) return;
      streamDone = false;
      queue.push({ audioBase64, onStart, onQueueDrained });
      lastDrainedCallback = onQueueDrained;
      if (!playing) {
        playNext(generation);
      }
    },

    markStreamDone() {
      streamDone = true;
      if (!playing && queue.length === 0 && lastDrainedCallback) {
        const cb = lastDrainedCallback;
        lastDrainedCallback = null;
        cb();
      }
    },

    stop() {
      generation += 1;
      queue.length = 0;
      playing = false;
      streamDone = false;
      lastDrainedCallback = null;
      stopMeter();
      audio.onplay = null;
      audio.onended = null;
      audio.onerror = null;
      audio.pause();
      audio.removeAttribute("src");
      revokeObjectUrl();
    },

    dispose() {
      if (disposed) return;
      disposed = true;
      this.stop();
      void audioContext?.close().catch(() => {});
      audioContext = null;
      analyser = null;
    },
  };
}
