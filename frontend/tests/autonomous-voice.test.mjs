import assert from "node:assert/strict";
import test from "node:test";

import {
  initialVoiceSessionContext,
  isTurnCurrent,
  voiceSessionReducer,
  voiceStateToCompanionEvent,
} from "../src/lib/voice/voice-state-machine.ts";
import { createVadTracker } from "../src/lib/voice/vad.ts";
import { createAutonomousVoiceController } from "../src/lib/voice/autonomous-voice-controller.ts";
import {
  createRequestGate,
  createTimedAbortController,
  isRequestGenerationCurrent,
  isSseTurnComplete,
  onSegmentEnded,
  resolveWaitingSegmentIndex,
  shouldFallbackToNonStreaming,
} from "../src/lib/voice/request-helpers.ts";

function deferred() {
  let resolve;
  let reject;
  const promise = new Promise((res, rej) => {
    resolve = res;
    reject = rej;
  });
  return { promise, resolve, reject };
}

function makeFakeHarness(overrides = {}) {
  let clock = 0;
  let levelListener = null;
  let unavailableListener = null;
  let activeAudioCallback = null;
  let utteranceStarts = 0;
  let utteranceFinishes = 0;
  let utteranceCancels = 0;
  let micDisposed = 0;
  let micEnabledCalls = [];
  let playbackUnlocks = 0;
  let playbackStops = 0;
  let playbackDisposes = 0;
  let enqueuedAudio = [];
  let activePlayback = null;
  let transcribeCalls = [];
  let sendTurnCalls = [];
  let states = [];
  let transcripts = [];
  let expressions = [];
  let errors = [];

  const mic = {
    setEnabled(enabled) {
      micEnabledCalls.push(enabled);
    },
    startUtterance(onAudioReady) {
      utteranceStarts += 1;
      activeAudioCallback = onAudioReady;
    },
    finishUtterance() {
      utteranceFinishes += 1;
      const cb = activeAudioCallback;
      activeAudioCallback = null;
      if (cb) cb(new Blob(["fake-audio"], { type: "audio/webm" }));
    },
    cancelUtterance() {
      utteranceCancels += 1;
      activeAudioCallback = null;
    },
    onLevel(cb) {
      levelListener = cb;
      return () => {
        if (levelListener === cb) levelListener = null;
      };
    },
    onUnavailable(cb) {
      unavailableListener = cb;
      return () => {
        if (unavailableListener === cb) unavailableListener = null;
      };
    },
    dispose() {
      micDisposed += 1;
      levelListener = null;
      activeAudioCallback = null;
    },
  };

  const playback = {
    unlock() {
      playbackUnlocks += 1;
    },
    enqueue(audioBase64, onStart, onQueueDrained) {
      enqueuedAudio.push(audioBase64);
      activePlayback = { audioBase64, onStart, onQueueDrained };
      onStart();
    },
    markStreamDone() {},
    stop() {
      playbackStops += 1;
      activePlayback = null;
    },
    dispose() {
      playbackDisposes += 1;
      activePlayback = null;
    },
  };

  const controller = createAutonomousVoiceController({
    openMicrophone: overrides.openMicrophone ?? (async () => mic),
    createPlayback: () => playback,
    transcribe:
      overrides.transcribe ??
      (async (blob, signal) => {
        transcribeCalls.push({ blob, signal });
        return { transcript: "Hello DoIt", language_code: "en-IN" };
      }),
    sendTurn:
      overrides.sendTurn ??
      (async (transcript, languageCode, signal, callbacks) => {
        sendTurnCalls.push({ transcript, languageCode, signal });
        callbacks.onAudioSegment("wav-segment-1");
        return { hasAudio: true, orbExpression: "happy" };
      }),
    onStateChange: (ctx) => states.push(ctx),
    onTranscript: (text) => transcripts.push(text),
    onExpression: (expr) => expressions.push(expr),
    onError: overrides.onError ?? ((message) => errors.push(message)),
    now: () => clock,
    vadConfig: {
      onsetMs: 100,
      minSpeechMs: 200,
      silenceTimeoutMs: 500,
      playbackEchoGuardMs: 200,
      postPlaybackCooldownMs: 300,
      ...overrides.vadConfig,
    },
  });

  const emitSpeechUtterance = (startAt = 1000) => {
    clock = startAt;
    controller.triggerSpeechLevel(0.25, clock);
    clock += 150; // confirms onset
    controller.triggerSpeechLevel(0.25, clock);
    clock += 300; // exceeds minSpeechMs
    controller.triggerSpeechLevel(0.01, clock);
    clock += 600; // exceeds silenceTimeoutMs
    controller.triggerSpeechLevel(0.01, clock);
  };

  const finishPlayback = () => {
    const pb = activePlayback;
    activePlayback = null;
    pb?.onQueueDrained();
  };

  const tick = async () => {
    await new Promise((resolve) => setTimeout(resolve, 0));
  };

  return {
    controller,
    emitSpeechUtterance,
    finishPlayback,
    tick,
    setClock: (ms) => { clock = ms; },
    getClock: () => clock,
    get states() { return states; },
    get stateNames() { return states.map((s) => s.state); },
    get transcripts() { return transcripts; },
    get expressions() { return expressions; },
    get errors() { return errors; },
    get enqueuedAudio() { return enqueuedAudio; },
    get transcribeCalls() { return transcribeCalls; },
    get sendTurnCalls() { return sendTurnCalls; },
    get utteranceStarts() { return utteranceStarts; },
    get utteranceFinishes() { return utteranceFinishes; },
    get utteranceCancels() { return utteranceCancels; },
    get micDisposed() { return micDisposed; },
    get micEnabledCalls() { return micEnabledCalls; },
    get playbackUnlocks() { return playbackUnlocks; },
    get playbackStops() { return playbackStops; },
    get playbackDisposes() { return playbackDisposes; },
    get activeAudioCallback() { return activeAudioCallback; },
    sendLevel: (level, atMs) => {
      clock = atMs;
      levelListener?.(level, atMs);
    },
    disconnectMicrophone: () => unavailableListener?.(),
  };
}

test("1-5. full autonomous loop: Start Voice -> VAD -> STT -> conversation -> TTS -> resume listening", async () => {
  const h = makeFakeHarness();

  await h.controller.start();
  assert.equal(h.controller.getContext().state, "LISTENING");
  assert.equal(h.playbackUnlocks, 1);
  assert.equal(h.utteranceStarts, 1);

  h.emitSpeechUtterance(1000);
  await h.tick();

  assert.equal(h.transcribeCalls.length, 1);
  assert.equal(h.sendTurnCalls.length, 1);
  assert.equal(h.sendTurnCalls[0].transcript, "Hello DoIt");
  assert.equal(h.sendTurnCalls[0].languageCode, "en-IN");
  assert.deepEqual(h.enqueuedAudio, ["wav-segment-1"]);
  assert.equal(h.controller.getContext().state, "SPEAKING");
  assert.equal(h.controller.getContext().generationActive, false);

  h.finishPlayback();
  assert.equal(h.controller.getContext().state, "LISTENING");
  assert.equal(h.utteranceStarts, 2, "resumes listening automatically after TTS finishes");
  assert.deepEqual(h.expressions, ["happy"]);
  const dedupedStates = h.stateNames.filter((state, idx, arr) => idx === 0 || state !== arr[idx - 1]);
  assert.deepEqual(dedupedStates, ["LISTENING", "TRANSCRIBING", "PROCESSING", "SPEAKING", "LISTENING"]);
});

test("6. user interruption (barge-in) stops current playback and prioritizes new speech", async () => {
  const h = makeFakeHarness();
  await h.controller.start();
  h.emitSpeechUtterance(1000);
  await h.tick();
  assert.equal(h.controller.getContext().state, "SPEAKING");
  const prevTurnId = h.controller.getContext().activeTurnId;

  // Sustained loud speech past echo guard triggers barge-in.
  h.sendLevel(0.6, 2500);
  h.sendLevel(0.6, 2900);

  assert.equal(h.playbackStops, 1);
  assert.equal(h.controller.getContext().state, "LISTENING");
  assert.ok(h.controller.getContext().activeTurnId > prevTurnId);
  assert.equal(h.utteranceStarts, 2);
});

test("7. echo and low-level playback leakage do not trigger barge-in or duplicate responses", async () => {
  const h = makeFakeHarness();
  await h.controller.start();
  h.emitSpeechUtterance(1000);
  await h.tick();
  assert.equal(h.controller.getContext().state, "SPEAKING");

  // During initial echo guard window, even loud pops are ignored.
  h.sendLevel(0.5, 2050);
  h.sendLevel(0.5, 2200);
  // After echo guard, normal leaked TTS volume below bargeInThreshold is ignored.
  h.sendLevel(0.22, 2600);
  h.sendLevel(0.25, 3000);

  assert.equal(h.controller.getContext().state, "SPEAKING");
  assert.equal(h.playbackStops, 0);
  assert.equal(h.sendTurnCalls.length, 1);

  // Immediately after playback ends, post-playback cooldown ignores tail echo.
  h.finishPlayback();
  const endedAt = h.getClock();
  h.sendLevel(0.3, endedAt + 50);
  h.sendLevel(0.3, endedAt + 200);
  assert.equal(h.controller.getContext().state, "LISTENING");
  assert.equal(h.utteranceFinishes, 1);
});

test("8. multiple simultaneous recordings and duplicate Start Voice calls are prevented", async () => {
  let openCalls = 0;
  const micGate = deferred();
  const h = makeFakeHarness({
    openMicrophone: async () => {
      openCalls += 1;
      await micGate.promise;
      return {
        setEnabled() {},
        startUtterance() {},
        finishUtterance() {},
        cancelUtterance() {},
        onLevel() { return () => {}; },
        dispose() {},
      };
    },
  });

  const first = h.controller.start();
  const second = h.controller.start();
  micGate.resolve();
  await Promise.all([first, second]);
  await h.controller.start();

  assert.equal(openCalls, 1);
  assert.equal(h.controller.getContext().state, "LISTENING");
});

test("9. stale STT and LLM responses are discarded after interruption or stop", async () => {
  const sttDeferred = deferred();
  const h = makeFakeHarness({
    transcribe: async () => sttDeferred.promise,
  });

  await h.controller.start();
  h.emitSpeechUtterance(1000);
  assert.equal(h.controller.getContext().state, "TRANSCRIBING");
  const staleTurnId = h.controller.getContext().activeTurnId;

  h.controller.pause();
  assert.equal(h.controller.getContext().state, "PAUSED");
  assert.equal(isTurnCurrent(h.controller.getContext(), staleTurnId), false);

  sttDeferred.resolve({ transcript: "Stale message", language_code: "en-IN" });
  await h.tick();

  assert.equal(h.sendTurnCalls.length, 0);
  assert.equal(h.enqueuedAudio.length, 0);
  assert.equal(h.controller.getContext().state, "PAUSED");
});

test("10. pause and resume suspend capture and cleanly restart listening", async () => {
  const h = makeFakeHarness();
  await h.controller.start();
  assert.equal(h.controller.getContext().state, "LISTENING");

  h.controller.pause();
  assert.equal(h.controller.getContext().state, "PAUSED");
  assert.deepEqual(h.micEnabledCalls, [false]);
  assert.equal(h.utteranceCancels, 1);

  h.controller.resume();
  assert.equal(h.controller.getContext().state, "LISTENING");
  assert.deepEqual(h.micEnabledCalls, [false, true]);
  assert.equal(h.utteranceStarts, 2);
});

test("11. Stop Voice aborts in-flight work and releases microphone and playback resources", async () => {
  const sttDeferred = deferred();
  let aborted = false;
  const h = makeFakeHarness({
    transcribe: async (_blob, signal) => {
      signal.addEventListener("abort", () => { aborted = true; });
      return sttDeferred.promise;
    },
  });

  await h.controller.start();
  h.emitSpeechUtterance(1000);
  h.controller.stop();

  assert.equal(h.controller.getContext().state, "STOPPED");
  assert.equal(aborted, true);
  assert.equal(h.micDisposed, 1);
  assert.equal(h.playbackStops, 1);
  assert.equal(h.playbackDisposes, 1);
});

test("12. microphone permission denial transitions cleanly to ERROR with a clear message", async () => {
  const denied = new Error("Permission denied");
  denied.name = "NotAllowedError";
  const h = makeFakeHarness({
    openMicrophone: async () => { throw denied; },
  });

  await h.controller.start();
  assert.equal(h.controller.getContext().state, "ERROR");
  assert.match(h.controller.getContext().error, /permission was denied/i);
  assert.deepEqual(voiceStateToCompanionEvent("ERROR"), { type: "ERROR" });
});

test("13-14. state machine prevents invalid transitions and VAD preserves single-turn context", () => {
  const started = voiceSessionReducer(initialVoiceSessionContext, { type: "START" });
  assert.equal(started.state, "LISTENING");
  assert.equal(started.recordingActive, true);

  // Stale turn event is ignored.
  const stale = voiceSessionReducer(started, { type: "SPEECH_CAPTURED", turnId: started.activeTurnId + 99 });
  assert.equal(stale, started);

  // No-audio response resumes listening cleanly without trapping in PROCESSING.
  const transcribing = voiceSessionReducer(started, { type: "SPEECH_CAPTURED", turnId: started.activeTurnId });
  assert.equal(transcribing.state, "TRANSCRIBING");
  const processing = voiceSessionReducer(transcribing, { type: "TRANSCRIPTION_DONE", turnId: transcribing.activeTurnId });
  const resumed = voiceSessionReducer(processing, {
    type: "GENERATION_DONE",
    turnId: processing.activeTurnId,
    hasAudio: false,
  });
  assert.equal(resumed.state, "LISTENING");
  assert.equal(resumed.recordingActive, true);
  assert.equal(resumed.generationActive, false);

  // Companion events mirror every voice session state.
  assert.deepEqual(voiceStateToCompanionEvent("LISTENING"), { type: "LISTENING" });
  assert.deepEqual(voiceStateToCompanionEvent("PROCESSING"), { type: "THINKING" });
  assert.deepEqual(voiceStateToCompanionEvent("SPEAKING"), { type: "SPEAKING" });
  assert.deepEqual(voiceStateToCompanionEvent("PAUSED"), { type: "IDLE" });
  assert.deepEqual(voiceStateToCompanionEvent("STOPPED"), { type: "IDLE" });

  // VAD ignores short cough/tap spikes below minSpeechMs.
  const vad = createVadTracker({ onsetMs: 100, minSpeechMs: 300, silenceTimeoutMs: 400 });
  assert.equal(vad.process(0.3, 0, "listening").type, "none");
  assert.equal(vad.process(0.3, 120, "listening").type, "speech_start");
  assert.equal(vad.process(0.01, 150, "listening").type, "none");
  assert.equal(vad.process(0.01, 600, "listening").type, "none");
});

test("15. quiet laptop microphone speech triggers default VAD without being starved by noise floor", () => {
  const vad = createVadTracker();
  // Simulate ambient room noise around 0.03 (previously drove effectiveStart up).
  for (let t = 0; t <= 1500; t += 50) {
    assert.equal(vad.process(0.03, t, "listening").type, "none");
  }
  // Normal quiet laptop speech around 0.085 (below the old 0.12 threshold!).
  assert.equal(vad.process(0.085, 1550, "listening").type, "none");
  assert.equal(vad.process(0.085, 1600, "listening").type, "none");
  assert.equal(vad.process(0.085, 1650, "listening").type, "speech_start");
  // Voiced speech lasts 400 ms, then trailing silence for 950 ms.
  assert.equal(vad.process(0.08, 2100, "listening").type, "none");
  assert.equal(vad.process(0.01, 2150, "listening").type, "none");
  const done = vad.process(0.01, 3100, "listening");
  assert.equal(done.type, "utterance_complete");
});

test("16. playback failure before onplay recovers cleanly to LISTENING instead of hanging in PROCESSING", async () => {
  let activeDrain = null;
  let utteranceStarts = 0;
  let mic = {
    setEnabled() {},
    startUtterance(onAudioReady) {
      utteranceStarts += 1;
      if (utteranceStarts === 1) {
        setTimeout(() => onAudioReady(new Blob(["fake"], { type: "audio/webm" })), 0);
      }
    },
    finishUtterance() {},
    cancelUtterance() {},
    onLevel() { return () => {}; },
    dispose() {},
  };
  let states = [];
  const controller = createAutonomousVoiceController({
    openMicrophone: async () => mic,
    createPlayback: () => ({
      unlock() {},
      enqueue(_audio, _onStart, onQueueDrained) {
        // Simulate audio.play() rejecting before onplay ever fires.
        activeDrain = onQueueDrained;
      },
      markStreamDone() {
        activeDrain?.();
      },
      stop() {},
      dispose() {},
    }),
    transcribe: async () => ({ transcript: "Testing recovery", language_code: "en-IN" }),
    sendTurn: async (_text, _lang, _signal, callbacks) => {
      callbacks.onAudioSegment("bad-audio");
      return { hasAudio: true };
    },
    onStateChange: (ctx) => states.push(ctx.state),
  });

  await controller.start();
  await new Promise((resolve) => setTimeout(resolve, 20));

  assert.equal(controller.getContext().state, "LISTENING");
  assert.equal(utteranceStarts, 2, "resumes listening after silent playback failure");
});

test("stream fallback is limited to a missing or unsupported streaming route", () => {
  assert.equal(shouldFallbackToNonStreaming(404), true);
  assert.equal(shouldFallbackToNonStreaming(405), true);
  for (const status of [0, 400, 422, 500, 502, 503]) {
    assert.equal(shouldFallbackToNonStreaming(status), false, `status ${status}`);
  }
});

test("timed abort controller resets its idle deadline and reports timeout", async () => {
  const timed = createTimedAbortController(15);
  await new Promise((resolve) => setTimeout(resolve, 8));
  timed.reset();
  await new Promise((resolve) => setTimeout(resolve, 8));
  assert.equal(timed.signal.aborted, false);
  await new Promise((resolve) => setTimeout(resolve, 12));
  assert.equal(timed.signal.aborted, true);
  assert.equal(timed.didTimeout(), true);
  timed.cleanup();
});

test("conversation request gate prevents duplicate turns and releases on finish or cancellation", () => {
  const gate = createRequestGate();
  assert.equal(gate.begin("attempt-1"), true);
  assert.equal(gate.begin("attempt-2"), false);
  assert.equal(gate.finish("attempt-2"), false);
  assert.equal(gate.finish("attempt-1"), true);
  assert.equal(gate.begin("attempt-3"), true);
  gate.cancel();
  assert.equal(gate.isActive(), false);
  assert.equal(gate.begin("retry-attempt"), true);
  assert.equal(gate.finish("retry-attempt"), true);
});

test("stale request generations are ignored and premature SSE EOF is not success", () => {
  assert.equal(isRequestGenerationCurrent(4, 4), true);
  assert.equal(isRequestGenerationCurrent(4, 5), false);
  assert.equal(isSseTurnComplete(false), false);
  assert.equal(isSseTurnComplete(true), true);
});

test("late arriving audio advances a segment that ended while the stream was open", () => {
  const ended = onSegmentEnded(0, 1, false);
  assert.equal(ended.waitingForNext, true);
  assert.equal(ended.shouldEmitThinking, true);
  assert.equal(resolveWaitingSegmentIndex(true, 0, 2), 1);
  assert.equal(resolveWaitingSegmentIndex(false, 0, 2), null);
});

test("STT failure reports an error and resumes automatic listening without sending a turn", async () => {
  const h = makeFakeHarness({
    transcribe: async () => { throw new Error("Speech transcription timed out."); },
  });
  await h.controller.start();
  h.emitSpeechUtterance(1000);
  await h.tick();

  assert.equal(h.controller.getContext().state, "LISTENING");
  assert.equal(h.sendTurnCalls.length, 0);
  assert.equal(h.utteranceStarts, 2);
});

test("conversation and TTS failures recover to listening for the next turn", async () => {
  const h = makeFakeHarness({
    sendTurn: async () => { throw new Error("Temporary voice response failure."); },
  });
  await h.controller.start();
  h.emitSpeechUtterance(1000);
  await h.tick();
  assert.equal(h.controller.getContext().state, "LISTENING");
  assert.equal(h.utteranceStarts, 2);
  assert.match(h.errors[0], /Temporary voice response failure/);
});

test("microphone disconnection ends the session and releases audio resources", async () => {
  const h = makeFakeHarness();
  await h.controller.start();
  h.disconnectMicrophone();

  assert.equal(h.controller.getContext().state, "ERROR");
  assert.match(h.controller.getContext().error, /microphone disconnected/i);
  assert.equal(h.micDisposed, 1);
  assert.equal(h.playbackDisposes, 1);
});

test("ending while microphone permission is pending discards and cleans up the late stream", async () => {
  const micGate = deferred();
  let lateMicDisposed = false;
  const h = makeFakeHarness({ openMicrophone: () => micGate.promise });
  const starting = h.controller.start();
  h.controller.stop();
  micGate.resolve({
    setEnabled() {},
    startUtterance() {},
    finishUtterance() {},
    cancelUtterance() {},
    onLevel() { return () => {}; },
    dispose() { lateMicDisposed = true; },
  });
  await starting;

  assert.equal(h.controller.getContext().state, "STOPPED");
  assert.equal(h.utteranceStarts, 0);
  assert.equal(lateMicDisposed, true);
});
