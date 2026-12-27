"use client";

import DoItMascot, { type AvatarState } from "./DoItMascot";
import type { CompanionState } from "@/lib/companion/state-machine";

interface Props {
  state: CompanionState;
  audioLevel: number;
  reducedMotion: boolean;
}

/** Compatibility adapter for existing R3F scenes that render CompanionCharacter. */
export default function CompanionCharacter({ state, audioLevel, reducedMotion }: Props) {
  const avatarState: AvatarState = state === "confused"
    ? "confirming"
    : state === "happy" || state === "success"
      ? "celebrating"
      : state === "executing"
        ? "thinking"
        : state;
  return <DoItMascot avatarState={avatarState} audioLevel={audioLevel} reducedMotion={reducedMotion} />;
}
