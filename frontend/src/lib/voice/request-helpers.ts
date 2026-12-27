export const DEFAULT_STT_TIMEOUT_MS = 25_000;
export const DEFAULT_STREAM_TIMEOUT_MS = 25_000;
export const DEFAULT_FALLBACK_TIMEOUT_MS = 30_000;

/**
 * Only fall back from /messages/stream to /messages when the streaming route
 * itself is unavailable (404 Not Found or 405 Method Not Allowed). Never retry
 * after 5xx server failures, 422 validation errors, timeouts, or network drops
 * because doing so duplicates user messages and doubles wait time.
 */
export function shouldFallbackToNonStreaming(status: number): boolean {
  return status === 404 || status === 405;
}

/** Single-flight gate for UI and hands-free conversation requests. */
export function createRequestGate() {
  let activeAttempt: string | null = null;
  return {
    begin(attemptId: string): boolean {
      if (activeAttempt !== null) return false;
      activeAttempt = attemptId;
      return true;
    },
    finish(attemptId: string): boolean {
      if (activeAttempt !== attemptId) return false;
      activeAttempt = null;
      return true;
    },
    cancel(): void {
      activeAttempt = null;
    },
    isActive(): boolean {
      return activeAttempt !== null;
    },
  };
}

export function isRequestGenerationCurrent(requestGeneration: number, currentGeneration: number): boolean {
  return requestGeneration === currentGeneration;
}

export function isSseTurnComplete(receivedDoneEvent: boolean): boolean {
  return receivedDoneEvent;
}

export interface TimedAbortHandle {
  signal: AbortSignal;
  reset: () => void;
  abort: () => void;
  cleanup: () => void;
  didTimeout: () => boolean;
}

/**
 * Wraps an AbortController with a resettable inactivity timeout and optional
 * upstream AbortSignal forwarding. Useful for both single fetches and SSE
 * streams where each received chunk resets the idle deadline.
 */
export function createTimedAbortController(
  timeoutMs: number,
  externalSignal?: AbortSignal,
): TimedAbortHandle {
  const controller = new AbortController();
  let timedOut = false;
  let timer: ReturnType<typeof setTimeout> | null = null;

  const clearTimer = () => {
    if (timer !== null) {
      clearTimeout(timer);
      timer = null;
    }
  };

  const reset = () => {
    if (controller.signal.aborted) return;
    clearTimer();
    timer = setTimeout(() => {
      timedOut = true;
      controller.abort();
    }, timeoutMs);
  };

  const onExternalAbort = () => {
    clearTimer();
    controller.abort();
  };

  if (externalSignal) {
    if (externalSignal.aborted) {
      controller.abort();
    } else {
      externalSignal.addEventListener("abort", onExternalAbort, { once: true });
    }
  }

  if (!controller.signal.aborted) {
    reset();
  }

  return {
    signal: controller.signal,
    reset,
    abort() {
      clearTimer();
      controller.abort();
    },
    cleanup() {
      clearTimer();
      if (externalSignal) {
        externalSignal.removeEventListener("abort", onExternalAbort);
      }
    },
    didTimeout: () => timedOut,
  };
}

export interface SegmentAdvanceResult {
  nextIndex: number;
  waitingForNext: boolean;
  shouldEmitIdle: boolean;
  shouldEmitThinking: boolean;
}

/**
 * Compute state transition when the currently playing audio segment finishes.
 * If more segments are already queued, advance immediately; otherwise if the
 * stream is still active, wait for the next segment to arrive without stalling.
 */
export function onSegmentEnded(
  currentIndex: number,
  segmentCount: number,
  streamComplete: boolean,
): SegmentAdvanceResult {
  if (currentIndex + 1 < segmentCount) {
    return {
      nextIndex: currentIndex + 1,
      waitingForNext: false,
      shouldEmitIdle: false,
      shouldEmitThinking: false,
    };
  }
  if (!streamComplete) {
    return {
      nextIndex: currentIndex,
      waitingForNext: true,
      shouldEmitIdle: false,
      shouldEmitThinking: true,
    };
  }
  return {
    nextIndex: currentIndex,
    waitingForNext: false,
    shouldEmitIdle: true,
    shouldEmitThinking: false,
  };
}

/**
 * Compute whether a waiting ReactiveAudio player should advance when new
 * segments arrive from an active SSE stream.
 */
export function resolveWaitingSegmentIndex(
  waitingForNext: boolean,
  currentIndex: number,
  segmentCount: number,
): number | null {
  if (!waitingForNext) return null;
  if (currentIndex + 1 < segmentCount) {
    return currentIndex + 1;
  }
  return null;
}
