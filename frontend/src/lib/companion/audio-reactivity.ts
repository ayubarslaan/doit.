export interface AudioLevelMonitor {
  start(): void;
  stop(): void;
  dispose(): void;
}

export function audioLevelFromSamples(samples: ArrayLike<number>): number {
  if (samples.length === 0) return 0;
  let sum = 0;
  for (let index = 0; index < samples.length; index += 1) {
    const centered = (samples[index] - 128) / 128;
    sum += centered * centered;
  }
  const rms = Math.sqrt(sum / samples.length);
  return Math.max(0, Math.min(1, rms * 2.4));
}

export function monitorMicrophone(
  stream: MediaStream,
  onLevel: (level: number) => void,
): AudioLevelMonitor {
  const context = new AudioContext();
  const source = context.createMediaStreamSource(stream);
  const analyser = context.createAnalyser();
  analyser.fftSize = 256;
  source.connect(analyser);
  return createMonitor(context, analyser, onLevel, source);
}

export function monitorAudioElement(
  element: HTMLAudioElement,
  onLevel: (level: number) => void,
): AudioLevelMonitor {
  const context = new AudioContext();
  const source = context.createMediaElementSource(element);
  const analyser = context.createAnalyser();
  analyser.fftSize = 256;
  source.connect(analyser);
  analyser.connect(context.destination);
  return createMonitor(context, analyser, onLevel, source);
}

function createMonitor(
  context: AudioContext,
  analyser: AnalyserNode,
  onLevel: (level: number) => void,
  source: MediaStreamAudioSourceNode | MediaElementAudioSourceNode,
): AudioLevelMonitor {
  const samples = new Uint8Array(analyser.fftSize);
  let frame = 0;
  let running = false;
  let lastReadAt = 0;

  const read = (time: number) => {
    if (!running) return;
    if (time - lastReadAt >= 50) {
      analyser.getByteTimeDomainData(samples);
      onLevel(audioLevelFromSamples(samples));
      lastReadAt = time;
    }
    frame = window.requestAnimationFrame(read);
  };

  return {
    start() {
      if (running) return;
      running = true;
      lastReadAt = 0;
      void context.resume();
      frame = window.requestAnimationFrame(read);
    },
    stop() {
      running = false;
      window.cancelAnimationFrame(frame);
      onLevel(0);
    },
    dispose() {
      running = false;
      window.cancelAnimationFrame(frame);
      source.disconnect();
      analyser.disconnect();
      onLevel(0);
      void context.close();
    },
  };
}
