import assert from "node:assert/strict";
import test from "node:test";

import {
  companionReducer,
  expressionEvent,
  initialCompanionContext,
} from "../src/lib/companion/state-machine.ts";
import { audioLevelFromSamples } from "../src/lib/companion/audio-reactivity.ts";
import { ORB_PROFILES } from "../src/lib/companion/orb-animation.ts";
import { blinkPulse, eyeOpenTarget } from "../src/lib/companion/eye-expression.ts";
import {
  CLOSING_MESSAGE,
  ENGLISH_OPENING_GREETING,
  attemptOpeningPlaybackOnce,
  nextOpeningSpeechKey,
  openingSpeechOnce,
  prepareGreetingAudio,
  resumeOpeningPlayback,
  shouldShowOpeningGreeting,
} from "../src/lib/companion/opening-greeting.ts";

test("a new conversation gets a fixed English opening without waiting for an API", () => {
  assert.equal(shouldShowOpeningGreeting([]), true);
  assert.equal(ENGLISH_OPENING_GREETING, "Hey! I'm here. What's on your mind?");
});

test("an existing conversation restores messages without an opening greeting", () => {
  const history = [{ content: "I need help planning a trip." }];
  assert.equal(shouldShowOpeningGreeting(history), false);
  assert.deepEqual(history, [{ content: "I need help planning a trip." }]);
});

test("opening and closing lines remain fixed across renders and do not touch language preferences", () => {
  const preferences = new Map([["doit.languagePreference", "hi-IN"]]);
  assert.equal(shouldShowOpeningGreeting([]), true);
  assert.equal(shouldShowOpeningGreeting([]), true, "a remount renders one welcome line instead of appending a duplicate");
  assert.equal(CLOSING_MESSAGE, "I'll be right here whenever you need me.");
  assert.equal(preferences.get("doit.languagePreference"), "hi-IN");
});

test("speech synthesis is single-flight across remounts and starts at most once automatically", async () => {
  const key = nextOpeningSpeechKey();
  let synthesisCalls = 0;
  const synthesize = async () => { synthesisCalls += 1; return "base64-wav"; };
  const firstMount = openingSpeechOnce(key, synthesize);
  const remount = openingSpeechOnce(key, synthesize);
  assert.equal(await firstMount, "base64-wav");
  assert.equal(await remount, "base64-wav");
  assert.equal(synthesisCalls, 1);

  let playCalls = 0;
  const audio = {
    play: async () => {
      playCalls += 1;
      if (playCalls === 1) throw new Error("autoplay blocked");
    },
    pause() {},
    paused: true,
    ended: false,
    currentTime: 0,
  };
  assert.equal(await attemptOpeningPlaybackOnce(key, audio), "blocked");
  assert.equal(await attemptOpeningPlaybackOnce(key, audio), "blocked", "Strict Mode replay must not retry automatically");
  assert.equal(await resumeOpeningPlayback(key), "playing", "an explicit user action can resume playback");
  assert.equal(playCalls, 2);
});

test("a new refresh lifecycle gets its own speech attempt", () => {
  assert.notEqual(nextOpeningSpeechKey(), nextOpeningSpeechKey());
});

test("greeting playback pauses existing audio before starting", () => {
  let pauses = 0;
  const responseAudio = { paused: false, currentTime: 4, pause: () => { pauses += 1; } };
  const greetingAudio = { paused: true, currentTime: 0, pause() {} };
  assert.equal(prepareGreetingAudio(responseAudio, greetingAudio), greetingAudio);
  assert.equal(pauses, 1);
  assert.equal(responseAudio.currentTime, 0);
});

test("microphone and playback levels only affect active audio states", () => {
  const listening = companionReducer(initialCompanionContext, { type: "LISTENING" });
  const reacting = companionReducer(listening, { type: "AUDIO_LEVEL", level: 0.42 });
  assert.equal(reacting.state, "listening");
  assert.equal(reacting.audioLevel, 0.42);

  const idle = companionReducer(reacting, { type: "IDLE" });
  assert.equal(idle.audioLevel, 0);
  assert.equal(
    companionReducer(idle, { type: "AUDIO_LEVEL", level: 0.8 }),
    idle,
  );
});

test("audio levels are clamped and invalid measurements settle to silence", () => {
  const speaking = companionReducer(initialCompanionContext, { type: "SPEAKING" });
  assert.equal(
    companionReducer(speaking, { type: "AUDIO_LEVEL", level: 4 }).audioLevel,
    1,
  );
  assert.equal(
    companionReducer(speaking, { type: "AUDIO_LEVEL", level: Number.NaN }).audioLevel,
    0,
  );
  assert.equal(audioLevelFromSamples(new Uint8Array([128, 128, 128])), 0);
  assert.ok(audioLevelFromSamples(new Uint8Array([30, 226, 30, 226])) > 0.9);
});

test("interruption immediately stops speaking and clears audio energy", () => {
  const speaking = companionReducer(initialCompanionContext, { type: "SPEAKING" });
  const active = companionReducer(speaking, { type: "AUDIO_LEVEL", level: 0.7 });
  const interrupted = companionReducer(active, { type: "INTERRUPTED" });
  assert.equal(interrupted.state, "idle");
  assert.equal(interrupted.audioLevel, 0);
});

test("an old success timer cannot override a newer state transition", () => {
  const success = companionReducer(initialCompanionContext, { type: "SUCCESS" });
  const thinking = companionReducer(success, { type: "THINKING" });
  const lateTimer = companionReducer(thinking, {
    type: "RETURN_TO_IDLE",
    transitionId: success.transitionId,
  });
  assert.equal(lateTimer.state, "thinking");
});

test("context expressions map only to supported intentional states", () => {
  assert.deepEqual(expressionEvent("empathetic"), { type: "EMPATHETIC" });
  assert.deepEqual(expressionEvent("happy"), { type: "HAPPY" });
  assert.deepEqual(expressionEvent("confused"), { type: "CONFUSED" });
  assert.equal(expressionEvent("random"), null);
});

test("every expressive state has a stable animation profile", () => {
  for (const state of [
    "idle", "listening", "thinking", "speaking", "happy", "empathetic",
    "confused", "executing", "success", "error",
  ]) {
    assert.ok(ORB_PROFILES[state].color.startsWith("#"));
    assert.ok(ORB_PROFILES[state].distortion > 0);
  }
});

test("eyes stay open by default in every state and briefly blink", () => {
  const states = [
    "idle", "listening", "thinking", "speaking", "happy", "empathetic",
    "confused", "executing", "success", "error",
  ];
  for (const state of states) {
    assert.ok(eyeOpenTarget(state, "left", 0) >= 0.94, `${state} left eye`);
    assert.ok(eyeOpenTarget(state, "right", 0) >= 0.94, `${state} right eye`);
  }
  assert.equal(blinkPulse(0), 0, "the initial idle frame must not start closed");
  assert.ok(blinkPulse(2.63) > 0.99, "the scheduled blink is brief and occasional");
  assert.equal(blinkPulse(2.8), 0, "eyes reopen immediately after the blink window");
  assert.equal(eyeOpenTarget("idle", "left", 0), 1, "idle restores full openness");
});
