import type { CompanionState } from "./state-machine";

const BLINK_PERIOD_SECONDS = 5.2;
const BLINK_DURATION_SECONDS = 0.16;
const BLINK_OFFSET_SECONDS = 2.65;
const MIN_BLINK_OPENNESS = 0.2;

export function blinkPulse(elapsedSeconds: number): number {
  const phase = (elapsedSeconds + BLINK_OFFSET_SECONDS) % BLINK_PERIOD_SECONDS;
  if (phase >= BLINK_DURATION_SECONDS) return 0;
  return Math.sin((phase / BLINK_DURATION_SECONDS) * Math.PI);
}

export function eyeOpenTarget(
  state: CompanionState,
  side: "left" | "right",
  blink: number,
): number {
  const baseOpenness = state === "happy" ? 0.94
    : state === "empathetic" ? 0.98
      : state === "success" ? 1.08
        : state === "listening" ? 1.03
          : state === "confused" && side === "left" ? 0.96
            : state === "confused" && side === "right" ? 1.04
              : 1;
  const safeBlink = Math.max(0, Math.min(1, blink));
  return Math.max(MIN_BLINK_OPENNESS, baseOpenness * (1 - safeBlink * 0.8));
}
