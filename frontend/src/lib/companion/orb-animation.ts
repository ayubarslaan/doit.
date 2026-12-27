import type { CompanionState } from "./state-machine";

export interface OrbProfile {
  color: string;
  glow: string;
  scale: number;
  breath: number;
  pulseRate: number;
  float: number;
  rotation: number;
  distortion: number;
  energy: number;
}

export const ORB_PROFILES: Record<CompanionState, OrbProfile> = {
  idle: {
    color: "#a783ff", glow: "#9064ff", scale: 1, breath: 0.032,
    pulseRate: 0.78, float: 0.075, rotation: 0.075, distortion: 0.035, energy: 0.32,
  },
  listening: {
    color: "#b7a0ff", glow: "#a68aff", scale: 1.025, breath: 0.025,
    pulseRate: 1.4, float: 0.035, rotation: 0.12, distortion: 0.04, energy: 0.5,
  },
  thinking: {
    color: "#9672f0", glow: "#7955d4", scale: 0.94, breath: 0.018,
    pulseRate: 0.48, float: 0.025, rotation: 0.2, distortion: 0.04, energy: 0.46,
  },
  speaking: {
    color: "#c1a8ff", glow: "#aa80ff", scale: 1.015, breath: 0.018,
    pulseRate: 2.2, float: 0.035, rotation: 0.12, distortion: 0.045, energy: 0.62,
  },
  happy: {
    color: "#d4b6ff", glow: "#bd7dff", scale: 1.04, breath: 0.045,
    pulseRate: 1.9, float: 0.14, rotation: 0.28, distortion: 0.05, energy: 0.9,
  },
  empathetic: {
    color: "#9a86dc", glow: "#8171c9", scale: 0.975, breath: 0.018,
    pulseRate: 0.42, float: 0.025, rotation: 0.035, distortion: 0.03, energy: 0.23,
  },
  confused: {
    color: "#ad91ee", glow: "#9471dc", scale: 0.99, breath: 0.025,
    pulseRate: 1.15, float: 0.04, rotation: 0.16, distortion: 0.045, energy: 0.44,
  },
  executing: {
    color: "#a78bfa", glow: "#8c68ef", scale: 1.015, breath: 0.022,
    pulseRate: 1.1, float: 0.035, rotation: 0.34, distortion: 0.04, energy: 0.7,
  },
  success: {
    color: "#e2c4ff", glow: "#c084fc", scale: 1.08, breath: 0.02,
    pulseRate: 1.7, float: 0.1, rotation: 0.2, distortion: 0.055, energy: 1,
  },
  error: {
    color: "#74658f", glow: "#635278", scale: 0.97, breath: 0.012,
    pulseRate: 0.7, float: 0.015, rotation: 0.08, distortion: 0.04, energy: 0.17,
  },
};

export function clampOrbAudioLevel(level: number): number {
  if (!Number.isFinite(level)) return 0;
  return Math.max(0, Math.min(1, level));
}
