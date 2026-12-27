"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { emitCompanionEvent } from "@/lib/companion/events";
import { expressionEvent } from "@/lib/companion/state-machine";
import { useAudioAnalyzer } from "@/lib/companion/useAudioAnalyzer";
import {
  onSegmentEnded,
  resolveWaitingSegmentIndex,
} from "@/lib/voice/request-helpers";

interface Props {
  audioBase64?: string | null;
  audioSegments?: string[];
  streamComplete?: boolean;
  autoPlay: boolean;
  finalExpression?: string | null;
  audioRef?: (element: HTMLAudioElement | null) => void;
  onPlaybackError?: (message: string) => void;
}

export default function ReactiveAudio({
  audioBase64,
  audioSegments,
  streamComplete = true,
  autoPlay,
  finalExpression,
  audioRef,
  onPlaybackError,
}: Props) {
  const elementRef = useRef<HTMLAudioElement>(null);
  const [element, setElement] = useState<HTMLAudioElement | null>(null);
  const [playing, setPlaying] = useState(false);
  const [segmentIndex, setSegmentIndex] = useState(0);
  const [waitingForNext, setWaitingForNext] = useState(false);
  const interruptedRef = useRef(false);
  const playedKeysRef = useRef<Set<string>>(new Set());
  const playbackErrorRef = useRef(onPlaybackError);
  const audioRefCallback = useRef(audioRef);

  const segments = audioSegments && audioSegments.length > 0
    ? audioSegments
    : audioBase64
      ? [audioBase64]
      : [];
  const currentAudio = segments[segmentIndex] ?? null;
  const currentKey = currentAudio ? `${segmentIndex}:${currentAudio.length}:${currentAudio.slice(0, 16)}` : null;

  useEffect(() => {
    playbackErrorRef.current = onPlaybackError;
  }, [onPlaybackError]);

  useEffect(() => {
    audioRefCallback.current = audioRef;
  }, [audioRef]);

  // If a previous segment ended before the next arrived, advance as soon as it lands.
  useEffect(() => {
    if (interruptedRef.current) return;
    const nextIndex = resolveWaitingSegmentIndex(waitingForNext, segmentIndex, segments.length);
    if (nextIndex !== null) {
      // Defer the update until after the current commit. This also handles a
      // segment arriving after the preceding element fired `ended`.
      const timer = window.setTimeout(() => {
        setWaitingForNext(false);
        setSegmentIndex(nextIndex);
      }, 0);
      return () => window.clearTimeout(timer);
    } else if (waitingForNext && streamComplete && segmentIndex + 1 >= segments.length) {
      const timer = window.setTimeout(() => {
        setWaitingForNext(false);
        emitCompanionEvent({ type: "IDLE" });
        const expression = expressionEvent(finalExpression);
        if (expression) emitCompanionEvent(expression);
      }, 0);
      return () => window.clearTimeout(timer);
    }
  }, [waitingForNext, segmentIndex, segments.length, streamComplete, finalExpression]);

  const onMetrics = useCallback(({ volume }: { volume: number }) => {
    emitCompanionEvent({ type: "AUDIO_LEVEL", level: volume });
  }, []);

  useAudioAnalyzer(element, playing, onMetrics);

  const attachAudio = useCallback((audio: HTMLAudioElement | null) => {
    elementRef.current = audio;
    setElement(audio);
    audioRefCallback.current?.(audio);
  }, []);

  useEffect(() => {
    if (!autoPlay || !currentAudio || !currentKey || !elementRef.current) return;
    if (playedKeysRef.current.has(currentKey)) return;
    interruptedRef.current = false;
    playedKeysRef.current.add(currentKey);
    void elementRef.current.play().catch(() => {
      playedKeysRef.current.delete(currentKey);
      playbackErrorRef.current?.("Audio playback was blocked. Use the audio controls to try again.");
    });
  }, [currentAudio, currentKey, autoPlay, segmentIndex]);

  if (!currentAudio) return null;

  return (
    <audio
      ref={attachAudio}
      className="mt-3 h-9 w-full max-w-sm"
      controls
      onPlay={() => {
        interruptedRef.current = false;
        emitCompanionEvent({ type: "SPEAKING" });
        setPlaying(true);
      }}
      onPause={(event) => {
        setPlaying(false);
        if (!event.currentTarget.ended) {
          interruptedRef.current = true;
          setWaitingForNext(false);
          emitCompanionEvent({ type: "INTERRUPTED" });
        }
      }}
      onEnded={() => {
        setPlaying(false);
        if (interruptedRef.current) return;
        const result = onSegmentEnded(segmentIndex, segments.length, streamComplete);
        setWaitingForNext(result.waitingForNext);
        if (result.nextIndex !== segmentIndex) {
          setSegmentIndex(result.nextIndex);
          return;
        }
        if (result.shouldEmitThinking) {
          emitCompanionEvent({ type: "THINKING" });
          return;
        }
        if (result.shouldEmitIdle) {
          emitCompanionEvent({ type: "IDLE" });
          const expression = expressionEvent(finalExpression);
          if (expression) emitCompanionEvent(expression);
        }
      }}
      onError={() => {
        setPlaying(false);
        setWaitingForNext(false);
        emitCompanionEvent({ type: "ERROR" });
        playbackErrorRef.current?.("Audio playback is unavailable. The text reply is available above.");
      }}
      src={`data:audio/wav;base64,${currentAudio}`}
    >
      Your browser could not play this response.
    </audio>
  );
}
