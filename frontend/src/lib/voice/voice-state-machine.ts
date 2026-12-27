import type { CompanionEvent } from "../companion/state-machine.ts";

export type VoiceSessionState =
  | "IDLE"
  | "LISTENING"
  | "TRANSCRIBING"
  | "PROCESSING"
  | "SPEAKING"
  | "PAUSED"
  | "ERROR"
  | "STOPPED";

export interface VoiceSessionContext {
  state: VoiceSessionState;
  activeTurnId: number;
  recordingActive: boolean;
  generationActive: boolean;
  playbackActive: boolean;
  error: string | null;
}

export type VoiceSessionEvent =
  | { type: "START" }
  | { type: "SPEECH_CAPTURED"; turnId: number }
  | { type: "TRANSCRIPTION_DONE"; turnId: number }
  | { type: "PLAYBACK_STARTED"; turnId: number }
  | { type: "PLAYBACK_ENDED"; turnId: number }
  | { type: "GENERATION_DONE"; turnId: number; hasAudio: boolean }
  | { type: "EMPTY_TRANSCRIPT"; turnId: number }
  | { type: "BARGE_IN" }
  | { type: "RECOVER"; turnId: number }
  | { type: "PAUSE" }
  | { type: "RESUME" }
  | { type: "STOP" }
  | { type: "FAIL"; error: string; turnId?: number };

export const initialVoiceSessionContext: VoiceSessionContext = {
  state: "IDLE",
  activeTurnId: 0,
  recordingActive: false,
  generationActive: false,
  playbackActive: false,
  error: null,
};

export function isTurnCurrent(context: VoiceSessionContext, turnId: number): boolean {
  return context.activeTurnId === turnId;
}

export function voiceSessionReducer(
  context: VoiceSessionContext,
  event: VoiceSessionEvent,
): VoiceSessionContext {
  switch (event.type) {
    case "START": {
      if (
        context.state === "LISTENING" ||
        context.state === "TRANSCRIBING" ||
        context.state === "PROCESSING" ||
        context.state === "SPEAKING"
      ) {
        return context;
      }
      return {
        state: "LISTENING",
        activeTurnId: context.activeTurnId + 1,
        recordingActive: true,
        generationActive: false,
        playbackActive: false,
        error: null,
      };
    }

    case "SPEECH_CAPTURED": {
      if (context.state !== "LISTENING" || event.turnId !== context.activeTurnId) {
        return context;
      }
      return {
        ...context,
        state: "TRANSCRIBING",
        recordingActive: false,
        generationActive: false,
        playbackActive: false,
        error: null,
      };
    }

    case "TRANSCRIPTION_DONE": {
      if (context.state !== "TRANSCRIBING" || event.turnId !== context.activeTurnId) {
        return context;
      }
      return { ...context, state: "PROCESSING", generationActive: true };
    }

    case "EMPTY_TRANSCRIPT": {
      if (context.state !== "TRANSCRIBING" || event.turnId !== context.activeTurnId) {
        return context;
      }
      return {
        state: "LISTENING",
        activeTurnId: context.activeTurnId + 1,
        recordingActive: true,
        generationActive: false,
        playbackActive: false,
        error: null,
      };
    }

    case "PLAYBACK_STARTED": {
      if (
        (context.state !== "PROCESSING" && context.state !== "SPEAKING") ||
        event.turnId !== context.activeTurnId
      ) {
        return context;
      }
      return {
        ...context,
        state: "SPEAKING",
        recordingActive: false,
        playbackActive: true,
        error: null,
      };
    }

    case "GENERATION_DONE": {
      if (event.turnId !== context.activeTurnId) {
        return context;
      }
      if (context.state === "PROCESSING" && !event.hasAudio) {
        return {
          state: "LISTENING",
          activeTurnId: context.activeTurnId + 1,
          recordingActive: true,
          generationActive: false,
          playbackActive: false,
          error: null,
        };
      }
      return {
        ...context,
        generationActive: false,
      };
    }

    case "PLAYBACK_ENDED": {
      if (context.state !== "SPEAKING" || event.turnId !== context.activeTurnId) {
        return context;
      }
      return {
        state: "LISTENING",
        activeTurnId: context.activeTurnId + 1,
        recordingActive: true,
        generationActive: false,
        playbackActive: false,
        error: null,
      };
    }

    case "BARGE_IN": {
      if (context.state !== "SPEAKING" && context.state !== "PROCESSING") {
        return context;
      }
      return {
        state: "LISTENING",
        activeTurnId: context.activeTurnId + 1,
        recordingActive: true,
        generationActive: false,
        playbackActive: false,
        error: null,
      };
    }

    case "RECOVER": {
      if (
        event.turnId !== context.activeTurnId ||
        (context.state !== "TRANSCRIBING" && context.state !== "PROCESSING" && context.state !== "SPEAKING")
      ) {
        return context;
      }
      return {
        state: "LISTENING",
        activeTurnId: context.activeTurnId + 1,
        recordingActive: true,
        generationActive: false,
        playbackActive: false,
        error: null,
      };
    }

    case "PAUSE": {
      if (
        context.state === "IDLE" ||
        context.state === "STOPPED" ||
        context.state === "PAUSED"
      ) {
        return context;
      }
      return {
        state: "PAUSED",
        activeTurnId: context.activeTurnId + 1,
        recordingActive: false,
        generationActive: false,
        playbackActive: false,
        error: null,
      };
    }

    case "RESUME": {
      if (context.state !== "PAUSED") {
        return context;
      }
      return {
        state: "LISTENING",
        activeTurnId: context.activeTurnId + 1,
        recordingActive: true,
        generationActive: false,
        playbackActive: false,
        error: null,
      };
    }

    case "STOP": {
      if (context.state === "STOPPED") {
        return context;
      }
      return {
        state: "STOPPED",
        activeTurnId: context.activeTurnId + 1,
        recordingActive: false,
        generationActive: false,
        playbackActive: false,
        error: null,
      };
    }

    case "FAIL": {
      if (context.state === "STOPPED" || context.state === "PAUSED") {
        return context;
      }
      if (event.turnId !== undefined && event.turnId !== context.activeTurnId) {
        return context;
      }
      return {
        state: "ERROR",
        activeTurnId: context.activeTurnId + 1,
        recordingActive: false,
        generationActive: false,
        playbackActive: false,
        error: event.error,
      };
    }

    default:
      return context;
  }
}

export function voiceStateToCompanionEvent(state: VoiceSessionState): CompanionEvent {
  switch (state) {
    case "LISTENING":
      return { type: "LISTENING" };
    case "PROCESSING":
    case "TRANSCRIBING":
      return { type: "THINKING" };
    case "SPEAKING":
      return { type: "SPEAKING" };
    case "ERROR":
      return { type: "ERROR" };
    case "PAUSED":
    case "STOPPED":
    case "IDLE":
    default:
      return { type: "IDLE" };
  }
}

export function voiceStateLabel(state: VoiceSessionState): string {
  switch (state) {
    case "LISTENING":
      return "Listening";
    case "PROCESSING":
      return "Thinking";
    case "TRANSCRIBING":
      return "Transcribing";
    case "SPEAKING":
      return "Speaking";
    case "PAUSED":
      return "Paused";
    case "ERROR":
      return "Error";
    case "STOPPED":
      return "Stopped";
    case "IDLE":
    default:
      return "Ready";
  }
}
