export type CompanionState =
  | "idle"
  | "listening"
  | "thinking"
  | "speaking"
  | "happy"
  | "empathetic"
  | "confused"
  | "executing"
  | "success"
  | "error";

export interface CompanionContext {
  state: CompanionState;
  audioLevel: number;
  transitionId: number;
  announcement: {
    title: string;
    message: string;
  } | null;
}

export type CompanionEvent =
  | { type: "LISTENING" }
  | { type: "THINKING" }
  | { type: "SPEAKING" }
  | { type: "IDLE" }
  | { type: "INTERRUPTED" }
  | { type: "AUDIO_LEVEL"; level: number }
  | { type: "HAPPY" }
  | { type: "EMPATHETIC" }
  | { type: "CONFUSED" }
  | { type: "EXECUTING" }
  | { type: "SUCCESS" }
  | { type: "ERROR" }
  | { type: "RETURN_TO_IDLE"; transitionId: number }
  | { type: "TASK_RECEIVED"; title: string; message: string }
  | { type: "TASK_COMPLETED"; title: string; message: string }
  | { type: "ANNOUNCEMENT_DISMISSED" };

export const initialCompanionContext: CompanionContext = {
  state: "idle",
  audioLevel: 0,
  transitionId: 0,
  announcement: null,
};

export function normalizeAudioLevel(level: number): number {
  if (!Number.isFinite(level)) return 0;
  return Math.max(0, Math.min(1, level));
}

export function expressionEvent(expression: unknown): CompanionEvent | null {
  switch (expression) {
    case "happy": return { type: "HAPPY" };
    case "empathetic": return { type: "EMPATHETIC" };
    case "confused": return { type: "CONFUSED" };
    default: return null;
  }
}

export function companionReducer(
  context: CompanionContext,
  event: CompanionEvent
): CompanionContext {
  if (event.type === "AUDIO_LEVEL") {
    if (context.state !== "listening" && context.state !== "speaking") {
      return context.audioLevel === 0 ? context : { ...context, audioLevel: 0 };
    }
    return { ...context, audioLevel: normalizeAudioLevel(event.level) };
  }

  if (event.type === "RETURN_TO_IDLE") {
    if (event.transitionId !== context.transitionId) return context;
    return moveTo(context, "idle", null);
  }

  if (event.type === "ANNOUNCEMENT_DISMISSED") {
    return moveTo(context, "idle", null);
  }

  switch (event.type) {
    case "LISTENING": return moveTo(context, "listening");
    case "THINKING": return moveTo(context, "thinking");
    case "SPEAKING": return moveTo(context, "speaking");
    case "IDLE":
    case "INTERRUPTED": return moveTo(context, "idle");
    case "HAPPY": return moveTo(context, "happy");
    case "EMPATHETIC": return moveTo(context, "empathetic");
    case "CONFUSED": return moveTo(context, "confused");
    case "EXECUTING": return moveTo(context, "executing");
    case "SUCCESS": return moveTo(context, "success");
    case "ERROR": return moveTo(context, "error");
    case "TASK_RECEIVED":
      return moveTo(context, "happy", {
        title: event.title,
        message: event.message,
      });
    case "TASK_COMPLETED":
      return moveTo(context, "success", {
        title: event.title,
        message: event.message,
      });
    default: return context;
  }
}

function moveTo(
  context: CompanionContext,
  state: CompanionState,
  announcement = context.announcement
): CompanionContext {
  return {
    state,
    audioLevel: 0,
    transitionId: context.transitionId + 1,
    announcement,
  };
}
