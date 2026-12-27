"use client";

import { useEffect, useRef } from "react";

export interface AudioMetrics {
  volume: number;
  bass: number;
  mid: number;
  treble: number;
}

type AudioSource = HTMLAudioElement | MediaStream | null;

/** Reads smoothed loudness and three frequency bands from live voice audio. */
export function useAudioAnalyzer(
  source: AudioSource,
  active: boolean,
  onMetrics: (metrics: AudioMetrics) => void,
): void {
  const callback = useRef(onMetrics);

  const connection = useRef<{
    context: AudioContext;
    analyser: AnalyserNode;
    time: Uint8Array<ArrayBuffer>;
    frequency: Uint8Array<ArrayBuffer>;
  } | null>(null);

  useEffect(() => {
    callback.current = onMetrics;
  }, [onMetrics]);

  useEffect(() => {
    if (!source || typeof AudioContext === "undefined") return;

    const context = new AudioContext();
    const analyser = context.createAnalyser();

    analyser.fftSize = 512;
    analyser.smoothingTimeConstant = 0.72;

    const isMediaStream =
      typeof MediaStream !== "undefined" && source instanceof MediaStream;

    const node = isMediaStream
      ? context.createMediaStreamSource(source as MediaStream)
      : context.createMediaElementSource(source as HTMLAudioElement);

    node.connect(analyser);

    if (!isMediaStream) {
      analyser.connect(context.destination);
    }

    connection.current = {
      context,
      analyser,
      time: new Uint8Array(new ArrayBuffer(analyser.fftSize)),
      frequency: new Uint8Array(
        new ArrayBuffer(analyser.frequencyBinCount),
      ),
    };

    return () => {
      connection.current = null;
      node.disconnect();
      analyser.disconnect();
      void context.close();
    };
  }, [source]);

  useEffect(() => {
    const current = connection.current;

    if (!current || !active) return;

    const { context, analyser, time, frequency } = current;

    let frame = 0;
    let lastSent = 0;
    let smoothed = 0;

    const read = (now: number) => {
      analyser.getByteTimeDomainData(time);
      analyser.getByteFrequencyData(frequency);

      let sum = 0;

      for (let i = 0; i < time.length; i += 1) {
        const sample = (time[i] - 128) / 128;
        sum += sample * sample;
      }

      const raw = Math.min(1, Math.sqrt(sum / time.length) * 3.4);

      smoothed += (raw - smoothed) * (raw > smoothed ? 0.42 : 0.2);

      const band = (start: number, end: number) => {
        let total = 0;

        for (let i = start; i < end; i += 1) {
          total += frequency[i] / 255;
        }

        return end > start ? total / (end - start) : 0;
      };

      if (now - lastSent >= 33) {
        callback.current({
          volume: Math.max(0, Math.min(1, smoothed)),
          bass: band(1, 10),
          mid: band(10, 50),
          treble: band(50, 128),
        });

        lastSent = now;
      }

      frame = window.requestAnimationFrame(read);
    };

    void context.resume();

    frame = window.requestAnimationFrame(read);

    return () => {
      window.cancelAnimationFrame(frame);
      void context.suspend();
    };
  }, [source, active]);
}
