export const ENGLISH_OPENING_GREETING = "Hey! I'm here. What's on your mind?";
export const CLOSING_MESSAGE = "I'll be right here whenever you need me.";

export type GreetingSpeechState = "idle" | "loading" | "playing" | "blocked" | "unavailable" | "cancelled";

interface GreetingPlayback {
  audio: HTMLAudioElement | null;
  attempted: boolean;
  attempt: Promise<GreetingSpeechState> | null;
  cancelled: boolean;
  state: GreetingSpeechState;
}

const speechRequests = new Map<string, Promise<string>>();
const playbackByKey = new Map<string, GreetingPlayback>();
const runtimeSessionId = `${Date.now()}-${Math.random().toString(36).slice(2)}`;
let openingNumber = 0;

export function openingSpeechKey(): string {
  return `${runtimeSessionId}:${openingNumber}`;
}

export function nextOpeningSpeechKey(): string {
  openingNumber += 1;
  return openingSpeechKey();
}

export function openingSpeechOnce(key: string, synthesize: () => Promise<string>): Promise<string> {
  const existing = speechRequests.get(key);
  if (existing) return existing;
  const request = synthesize();
  speechRequests.set(key, request);
  return request;
}

function playbackFor(key: string): GreetingPlayback {
  let playback = playbackByKey.get(key);
  if (!playback) {
    playback = { audio: null, attempted: false, attempt: null, cancelled: false, state: "idle" };
    playbackByKey.set(key, playback);
  }
  return playback;
}

export function openingAudioFor(key: string, audioBase64: string): HTMLAudioElement {
  const playback = playbackFor(key);
  if (!playback.audio) playback.audio = new Audio(`data:audio/wav;base64,${audioBase64}`);
  return playback.audio;
}

export function openingSpeechState(key: string): GreetingSpeechState {
  return playbackFor(key).state;
}

export async function attemptOpeningPlaybackOnce(key: string, audio: HTMLAudioElement): Promise<GreetingSpeechState> {
  const playback = playbackFor(key);
  playback.audio = audio;
  if (playback.cancelled) return playback.state;
  if (playback.attempt) return playback.attempt;
  if (playback.attempted) return playback.state;
  playback.attempted = true;
  playback.attempt = (async () => {
    try {
      await audio.play();
      playback.state = playback.cancelled ? "cancelled" : "playing";
    } catch {
      playback.state = playback.cancelled ? "cancelled" : "blocked";
    }
    return playback.state;
  })();
  return playback.attempt;
}

export async function resumeOpeningPlayback(key: string): Promise<GreetingSpeechState> {
  const playback = playbackFor(key);
  if (!playback.audio || playback.cancelled) return playback.state;
  try {
    await playback.audio.play();
    playback.state = "playing";
  } catch {
    playback.state = "blocked";
  }
  return playback.state;
}

export function cancelOpeningPlayback(key: string): void {
  const playback = playbackFor(key);
  playback.cancelled = true;
  playback.state = "cancelled";
  playback.audio?.pause();
}

export function prepareGreetingAudio<T extends Pick<HTMLAudioElement, "paused" | "currentTime" | "pause">>(
  activeAudio: T | null,
  greetingAudio: T,
): T {
  if (activeAudio && activeAudio !== greetingAudio && !activeAudio.paused) {
    activeAudio.pause();
    activeAudio.currentTime = 0;
  }
  return greetingAudio;
}

export function shouldShowOpeningGreeting(restoredMessages: readonly unknown[]): boolean {
  return restoredMessages.length === 0;
}
