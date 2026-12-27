export type VadMode = "listening" | "speaking" | "cooldown" | "suspended";

export interface VadConfig {
  /** Minimum RMS level (0..1) to start counting speech onset while listening. */
  speechStartThreshold: number;
  /** RMS level (0..1) below which the speaker is considered silent (hysteresis). */
  speechEndThreshold: number;
  /** Sustained energy duration (ms) required before confirming speech onset. */
  onsetMs: number;
  /** Minimum total utterance duration (ms) before silence triggers submission. */
  minSpeechMs: number;
  /** Trailing silence duration (ms) required to finalize an utterance. */
  silenceTimeoutMs: number;
  /** Safety cap (ms) matching Sarvam Saaras's 30-second synchronous limit. */
  maxUtteranceMs: number;
  /** Higher energy threshold (0..1) required to interrupt active TTS playback. */
  bargeInThreshold: number;
  /** Sustained duration (ms) above bargeInThreshold required to interrupt TTS. */
  bargeInMinMs: number;
  /** Initial window (ms) after TTS starts where barge-in is suppressed against speaker pop. */
  playbackEchoGuardMs: number;
  /** Cooldown window (ms) after TTS ends to ignore room reverb / echo tail. */
  postPlaybackCooldownMs: number;
}

export const DEFAULT_VAD_CONFIG: VadConfig = {
  speechStartThreshold: 0.055,
  speechEndThreshold: 0.032,
  onsetMs: 100,
  minSpeechMs: 220,
  silenceTimeoutMs: 900,
  maxUtteranceMs: 28_000,
  bargeInThreshold: 0.28,
  bargeInMinMs: 260,
  playbackEchoGuardMs: 260,
  postPlaybackCooldownMs: 320,
};

export type VadEvent =
  | { type: "none" }
  | { type: "speech_start" }
  | { type: "utterance_complete"; durationMs: number }
  | { type: "barge_in" };

export interface VadTracker {
  process(level: number, nowMs: number, mode: VadMode): VadEvent;
  markPlaybackStarted(nowMs: number): void;
  markPlaybackEnded(nowMs: number): void;
  isInCooldown(nowMs: number): boolean;
  reset(): void;
}

export function createVadTracker(overrides: Partial<VadConfig> = {}): VadTracker {
  const config: VadConfig = { ...DEFAULT_VAD_CONFIG, ...overrides };

  let speaking = false;
  let speechStartAt: number | null = null;
  let onsetCandidateAt: number | null = null;
  let silenceStartAt: number | null = null;
  let bargeInCandidateAt: number | null = null;
  let playbackStartedAt: number | null = null;
  let cooldownUntil = 0;
  let noiseFloor = 0.02;

  const resetSpeechState = () => {
    speaking = false;
    speechStartAt = null;
    onsetCandidateAt = null;
    silenceStartAt = null;
    bargeInCandidateAt = null;
  };

  return {
    markPlaybackStarted(nowMs: number) {
      playbackStartedAt = nowMs;
      bargeInCandidateAt = null;
      resetSpeechState();
      playbackStartedAt = nowMs;
    },

    markPlaybackEnded(nowMs: number) {
      playbackStartedAt = null;
      cooldownUntil = nowMs + config.postPlaybackCooldownMs;
      resetSpeechState();
    },

    isInCooldown(nowMs: number) {
      return nowMs < cooldownUntil;
    },

    reset() {
      playbackStartedAt = null;
      cooldownUntil = 0;
      noiseFloor = 0.02;
      resetSpeechState();
    },

    process(rawLevel: number, nowMs: number, mode: VadMode): VadEvent {
      const level = Number.isFinite(rawLevel) ? Math.max(0, Math.min(1, rawLevel)) : 0;

      if (mode === "suspended" || mode === "cooldown") {
        onsetCandidateAt = null;
        bargeInCandidateAt = null;
        return { type: "none" };
      }

      if (mode === "listening" && nowMs < cooldownUntil) {
        onsetCandidateAt = null;
        return { type: "none" };
      }

      if (mode === "speaking") {
        // Ignore the initial playback burst and low-level speaker leakage.
        if (
          playbackStartedAt !== null &&
          nowMs - playbackStartedAt < config.playbackEchoGuardMs
        ) {
          bargeInCandidateAt = null;
          return { type: "none" };
        }

        const effectiveBargeIn = Math.max(config.bargeInThreshold, noiseFloor * 3.0);
        if (level >= effectiveBargeIn) {
          if (bargeInCandidateAt === null) {
            bargeInCandidateAt = nowMs;
          } else if (nowMs - bargeInCandidateAt >= config.bargeInMinMs) {
            resetSpeechState();
            playbackStartedAt = null;
            return { type: "barge_in" };
          }
        } else {
          bargeInCandidateAt = null;
        }
        return { type: "none" };
      }

      // mode === "listening"
      const effectiveStart = Math.max(config.speechStartThreshold, noiseFloor * 2.2);
      const effectiveEnd = Math.max(config.speechEndThreshold, noiseFloor * 1.4);

      if (!speaking) {
        // Slowly adapt noise floor only when below threshold, clamped so real speech is never starved.
        if (level < effectiveStart) {
          noiseFloor = Math.min(0.035, noiseFloor * 0.96 + level * 0.04);
          onsetCandidateAt = null;
          return { type: "none" };
        }

        if (onsetCandidateAt === null) {
          onsetCandidateAt = nowMs;
          return { type: "none" };
        }

        if (nowMs - onsetCandidateAt >= config.onsetMs) {
          speaking = true;
          speechStartAt = onsetCandidateAt;
          silenceStartAt = null;
          onsetCandidateAt = null;
          return { type: "speech_start" };
        }
        return { type: "none" };
      }

      // Currently inside an active utterance.
      const durationMs = speechStartAt !== null ? nowMs - speechStartAt : 0;
      if (durationMs >= config.maxUtteranceMs) {
        resetSpeechState();
        return { type: "utterance_complete", durationMs };
      }

      if (level >= effectiveEnd) {
        silenceStartAt = null;
        return { type: "none" };
      }

      if (silenceStartAt === null) {
        silenceStartAt = nowMs;
        return { type: "none" };
      }

      if (nowMs - silenceStartAt >= config.silenceTimeoutMs) {
        const voicedDurationMs =
          speechStartAt !== null ? silenceStartAt - speechStartAt : 0;
        if (voicedDurationMs >= config.minSpeechMs) {
          resetSpeechState();
          return { type: "utterance_complete", durationMs: voicedDurationMs };
        }
        // Too short (e.g. cough/tap): discard and keep listening.
        resetSpeechState();
      }
      return { type: "none" };
    },
  };
}
