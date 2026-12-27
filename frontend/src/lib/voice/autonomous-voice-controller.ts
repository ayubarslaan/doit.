import {
  initialVoiceSessionContext,
  isTurnCurrent,
  voiceSessionReducer,
  type VoiceSessionContext,
  type VoiceSessionEvent,
} from "./voice-state-machine.ts";
import { createVadTracker, type VadConfig, type VadMode } from "./vad.ts";

export interface TranscriptionResult {
  transcript: string;
  language_code?: string | null;
}

export interface StreamTurnCallbacks {
  onAudioSegment(audioBase64: string): void;
  onTextDelta?(text: string): void;
  onDone?(info: { hasAudio: boolean; orbExpression?: string | null }): void;
}

export interface MicrophoneHandle {
  setEnabled(enabled: boolean): void;
  startUtterance(onAudioReady: (blob: Blob) => void): void;
  finishUtterance(): void;
  cancelUtterance(): void;
  onLevel(callback: (level: number, nowMs: number) => void): () => void;
  onUnavailable?(callback: () => void): () => void;
  dispose(): void;
}

export interface PlaybackHandle {
  unlock(): void;
  enqueue(audioBase64: string, onStart: () => void, onQueueDrained: () => void): void;
  markStreamDone(): void;
  stop(): void;
  dispose(): void;
}

export interface VoiceControllerDeps {
  openMicrophone(): Promise<MicrophoneHandle>;
  createPlayback(): PlaybackHandle;
  transcribe(blob: Blob, signal: AbortSignal): Promise<TranscriptionResult>;
  sendTurn(
    transcript: string,
    languageCode: string | undefined,
    signal: AbortSignal,
    callbacks: StreamTurnCallbacks,
  ): Promise<{ hasAudio: boolean; orbExpression?: string | null }>;
  onStateChange(context: VoiceSessionContext): void;
  onTranscript?(transcript: string): void;
  onExpression?(expression: string | null | undefined): void;
  onError?(message: string): void;
  onDebug?(event: string, data?: Record<string, unknown>): void;
  now?(): number;
  vadConfig?: Partial<VadConfig>;
  /** Wait/abort behavior when testing barge-in timing. */
  bargeInEnabled?: boolean;
}

export interface AutonomousVoiceController {
  getContext(): VoiceSessionContext;
  start(): Promise<void>;
  pause(): void;
  resume(): void;
  stop(): void;
  /** Exposed for deterministic tests and manual triggering. */
  triggerSpeechLevel(level: number, nowMs?: number): void;
  dispose(): void;
}

function friendlyMicError(err: unknown): string {
  if (err && typeof err === "object" && "name" in err) {
    const name = String((err as { name: unknown }).name);
    if (name === "NotAllowedError" || name === "PermissionDeniedError") {
      return "Microphone permission was denied. Allow microphone access to use Voice Mode.";
    }
    if (name === "NotFoundError" || name === "DevicesNotFoundError") {
      return "No microphone was found on this device.";
    }
    if (name === "NotReadableError" || name === "TrackStartError") {
      return "Your microphone is currently in use by another app.";
    }
  }
  return err instanceof Error ? err.message : "Could not access the microphone.";
}

export function createAutonomousVoiceController(
  deps: VoiceControllerDeps,
): AutonomousVoiceController {
  const now = deps.now ?? (() => Date.now());
  const bargeInEnabled = deps.bargeInEnabled ?? true;
  const vad = createVadTracker(deps.vadConfig);

  let context: VoiceSessionContext = initialVoiceSessionContext;
  let mic: MicrophoneHandle | null = null;
  let unsubscribeLevel: (() => void) | null = null;
  let unsubscribeUnavailable: (() => void) | null = null;
  let playback: PlaybackHandle | null = null;
  let activeAbort: AbortController | null = null;
  let starting = false;
  let sessionGeneration = 0;
  let utteranceRecording = false;
  let disposed = false;

  const emit = (event: VoiceSessionEvent): VoiceSessionContext => {
    const prevState = context.state;
    const next = voiceSessionReducer(context, event);
    if (next !== context) {
      context = next;
      deps.onDebug?.("state_transition", {
        event: event.type,
        from: prevState,
        to: next.state,
        turnId: next.activeTurnId,
      });
      deps.onStateChange(context);
    } else if (
      event.type !== "AUDIO_LEVEL" as string &&
      event.type !== "GENERATION_DONE"
    ) {
      deps.onDebug?.("state_ignored", {
        event: event.type,
        state: context.state,
        turnId: context.activeTurnId,
      });
    }
    return context;
  };

  const abortInFlight = () => {
    if (activeAbort) {
      const controller = activeAbort;
      activeAbort = null;
      controller.abort();
    }
  };

  const cleanupMic = () => {
    if (unsubscribeLevel) {
      unsubscribeLevel();
      unsubscribeLevel = null;
    }
    if (unsubscribeUnavailable) {
      unsubscribeUnavailable();
      unsubscribeUnavailable = null;
    }
    if (mic) {
      const currentMic = mic;
      mic = null;
      utteranceRecording = false;
      currentMic.cancelUtterance();
      currentMic.dispose();
    }
  };

  const cleanupPlayback = () => {
    if (playback) {
      const currentPlayback = playback;
      playback = null;
      currentPlayback.stop();
      currentPlayback.dispose();
    }
  };

  const startNextUtterance = (turnId: number) => {
    if (disposed || !mic || !isTurnCurrent(context, turnId) || context.state !== "LISTENING") {
      return;
    }
    if (utteranceRecording) return;
    utteranceRecording = true;
    mic.startUtterance((blob) => {
      utteranceRecording = false;
      void handleCapturedAudio(blob, turnId);
    });
  };

  const handleCapturedAudio = async (blob: Blob, turnId: number) => {
    if (disposed || !isTurnCurrent(context, turnId) || context.state !== "LISTENING") {
      deps.onDebug?.("audio_ignored", {
        reason: disposed ? "disposed" : !isTurnCurrent(context, turnId) ? "stale_turn" : "wrong_state",
        state: context.state,
        turnId,
        activeTurnId: context.activeTurnId,
      });
      return;
    }
    if (!blob || blob.size === 0) {
      deps.onDebug?.("audio_empty", { turnId });
      // Nothing recorded; seamlessly continue listening.
      startNextUtterance(turnId);
      return;
    }

    deps.onDebug?.("transcribe_start", { turnId, blobSize: blob.size, blobType: blob.type || "unknown" });
    emit({ type: "SPEECH_CAPTURED", turnId });
    if (!isTurnCurrent(context, turnId)) return;

    abortInFlight();
    const controller = new AbortController();
    activeAbort = controller;

    try {
      const stt = await deps.transcribe(blob, controller.signal);
      if (disposed || controller.signal.aborted || !isTurnCurrent(context, turnId)) {
        deps.onDebug?.("transcribe_discarded", {
          turnId,
          aborted: controller.signal.aborted,
          activeTurnId: context.activeTurnId,
        });
        return;
      }

      const transcript = (stt.transcript ?? "").trim();
      deps.onDebug?.("transcribe_result", {
        turnId,
        languageCode: stt.language_code ?? null,
        transcriptLength: transcript.length,
      });
      if (!transcript) {
        emit({ type: "EMPTY_TRANSCRIPT", turnId });
        if (context.state === "LISTENING") {
          startNextUtterance(context.activeTurnId);
        }
        return;
      }

      deps.onTranscript?.(transcript);
      emit({ type: "TRANSCRIPTION_DONE", turnId });

      let queuedAudio = false;
      let streamFinished = false;
      let drainedEarly = false;
      let lastExpression: string | null | undefined = null;

      const finishPlaybackTurn = () => {
        if (disposed || !isTurnCurrent(context, turnId)) return;
        vad.markPlaybackEnded(now());
        if (lastExpression) deps.onExpression?.(lastExpression);
        if (context.state === "SPEAKING") {
          deps.onDebug?.("playback_turn_complete", { turnId });
          emit({ type: "PLAYBACK_ENDED", turnId });
        } else if (context.state === "PROCESSING") {
          // Playback drained or failed before onplay ever fired; recover to LISTENING.
          deps.onDebug?.("playback_recovered_without_play", { turnId });
          emit({ type: "GENERATION_DONE", turnId, hasAudio: false });
        }
        if (context.state === "LISTENING") {
          startNextUtterance(context.activeTurnId);
        }
      };

      const onAudioSegment = (audioBase64: string) => {
        if (
          disposed ||
          controller.signal.aborted ||
          !isTurnCurrent(context, turnId) ||
          !audioBase64
        ) {
          return;
        }
        if (!playback) {
          playback = deps.createPlayback();
        }
        queuedAudio = true;
        drainedEarly = false;
        deps.onDebug?.("tts_segment_queued", { turnId, base64Chars: audioBase64.length });
        playback.enqueue(
          audioBase64,
          () => {
            if (disposed || !isTurnCurrent(context, turnId)) return;
            if (context.state !== "SPEAKING") {
              vad.markPlaybackStarted(now());
              emit({ type: "PLAYBACK_STARTED", turnId });
            }
          },
          () => {
            if (disposed || !isTurnCurrent(context, turnId)) return;
            if (streamFinished) {
              finishPlaybackTurn();
            } else {
              drainedEarly = true;
            }
          },
        );
      };

      deps.onDebug?.("conversation_start", { turnId, languageCode: stt.language_code ?? null });
      const outcome = await deps.sendTurn(
        transcript,
        stt.language_code || undefined,
        controller.signal,
        {
          onAudioSegment,
        },
      );

      if (disposed || controller.signal.aborted || !isTurnCurrent(context, turnId)) {
        deps.onDebug?.("conversation_discarded", {
          turnId,
          aborted: controller.signal.aborted,
          activeTurnId: context.activeTurnId,
        });
        return;
      }

      streamFinished = true;
      lastExpression = outcome.orbExpression;
      const hasAudio = queuedAudio || outcome.hasAudio;
      deps.onDebug?.("conversation_done", { turnId, hasAudio, drainedEarly });
      if (playback && hasAudio) {
        playback.markStreamDone();
      }

      const nextAfterGen = emit({ type: "GENERATION_DONE", turnId, hasAudio });
      if (drainedEarly && hasAudio && (nextAfterGen.state === "SPEAKING" || nextAfterGen.state === "PROCESSING")) {
        finishPlaybackTurn();
      } else if (!hasAudio && nextAfterGen.state === "LISTENING") {
        if (lastExpression) deps.onExpression?.(lastExpression);
        startNextUtterance(nextAfterGen.activeTurnId);
      }
    } catch (err) {
      if (disposed || controller.signal.aborted || !isTurnCurrent(context, turnId)) {
        deps.onDebug?.("turn_aborted", { turnId });
        return;
      }
      if (err && typeof err === "object" && "name" in err && (err as { name: string }).name === "AbortError") {
        deps.onDebug?.("turn_aborted", { turnId });
        return;
      }
      const message = err instanceof Error ? err.message : "Voice conversation error.";
      deps.onDebug?.("turn_error", { turnId, error: message });
      deps.onError?.(message);
      playback?.stop();
      vad.markPlaybackEnded(now());
      emit({ type: "RECOVER", turnId });
      if (context.state === "LISTENING") {
        startNextUtterance(context.activeTurnId);
      }
    } finally {
      if (activeAbort === controller) {
        activeAbort = null;
      }
    }
  };

  const handleBargeIn = () => {
    playback?.stop();
    abortInFlight();
    vad.reset();
    emit({ type: "BARGE_IN" });
    if (context.state === "LISTENING") {
      startNextUtterance(context.activeTurnId);
    }
  };

  const currentVadMode = (nowMs: number): VadMode => {
    if (context.state === "LISTENING") {
      return vad.isInCooldown(nowMs) ? "cooldown" : "listening";
    }
    if (context.state === "SPEAKING") {
      return bargeInEnabled ? "speaking" : "suspended";
    }
    return "suspended";
  };

  const processLevel = (level: number, nowMs: number) => {
    if (disposed) return;
    const mode = currentVadMode(nowMs);
    const event = vad.process(level, nowMs, mode);
    if (event.type === "speech_start") {
      deps.onDebug?.("vad_speech_start", { level: Number(level.toFixed(4)), mode });
    } else if (event.type === "utterance_complete" && context.state === "LISTENING") {
      deps.onDebug?.("vad_speech_end", {
        durationMs: Math.round(event.durationMs),
        utteranceRecording,
      });
      if (utteranceRecording) {
        mic?.finishUtterance();
      }
    } else if (event.type === "barge_in" && context.state === "SPEAKING") {
      deps.onDebug?.("vad_barge_in", { level: Number(level.toFixed(4)) });
      handleBargeIn();
    }
  };

  return {
    getContext() {
      return context;
    },

    async start() {
      if (disposed || starting) return;
      if (
        context.state === "LISTENING" ||
        context.state === "TRANSCRIBING" ||
        context.state === "PROCESSING" ||
        context.state === "SPEAKING"
      ) {
        return;
      }
      if (context.state === "PAUSED") {
        this.resume();
        return;
      }

      starting = true;
      const startGeneration = sessionGeneration;
      try {
        if (!playback) {
          playback = deps.createPlayback();
        }
        // Unlock playback inside the user's Start Voice click gesture.
        playback.unlock();

        const openedMic = await deps.openMicrophone();
        if (disposed || startGeneration !== sessionGeneration || context.state === "STOPPED") {
          openedMic.dispose();
          return;
        }
        mic = openedMic;
        vad.reset();
        unsubscribeLevel = mic.onLevel((level, timestamp) => {
          processLevel(level, timestamp);
        });
        unsubscribeUnavailable = mic.onUnavailable?.(() => {
          if (disposed || !mic) return;
          const error = "Microphone disconnected. End this session and start Voice again.";
          deps.onError?.(error);
          cleanupMic();
          abortInFlight();
          cleanupPlayback();
          emit({ type: "FAIL", error });
        }) ?? null;
        emit({ type: "START" });
        startNextUtterance(context.activeTurnId);
      } catch (err) {
        cleanupMic();
        cleanupPlayback();
        emit({ type: "FAIL", error: friendlyMicError(err) });
      } finally {
        starting = false;
      }
    },

    pause() {
      if (disposed) return;
      sessionGeneration += 1;
      abortInFlight();
      playback?.stop();
      if (mic) {
        utteranceRecording = false;
        mic.cancelUtterance();
        mic.setEnabled(false);
      }
      vad.reset();
      emit({ type: "PAUSE" });
    },

    resume() {
      if (disposed || context.state !== "PAUSED" || !mic) return;
      mic.setEnabled(true);
      vad.reset();
      const nextAfterResume = emit({ type: "RESUME" });
      if (nextAfterResume.state === "LISTENING") {
        startNextUtterance(nextAfterResume.activeTurnId);
      }
    },

    stop() {
      if (disposed) return;
      sessionGeneration += 1;
      abortInFlight();
      cleanupPlayback();
      cleanupMic();
      vad.reset();
      emit({ type: "STOP" });
    },

    triggerSpeechLevel(level: number, nowMs?: number) {
      processLevel(level, nowMs ?? now());
    },

    dispose() {
      if (disposed) return;
      disposed = true;
      sessionGeneration += 1;
      abortInFlight();
      cleanupPlayback();
      cleanupMic();
      vad.reset();
    },
  };
}
