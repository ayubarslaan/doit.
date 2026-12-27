"use client";

import { useEffect, useReducer, useSyncExternalStore } from "react";
import MascotCanvas from "./MascotCanvas";

import {
  companionReducer,
  initialCompanionContext,
} from "@/lib/companion/state-machine";

import { subscribeToCompanionEvents } from "@/lib/companion/events";

const subscribeToMotionPreference = (onChange: () => void) => {
  const preference = window.matchMedia("(prefers-reduced-motion: reduce)");
  preference.addEventListener("change", onChange);
  return () => preference.removeEventListener("change", onChange);
};

const getMotionPreference = () =>
  typeof window !== "undefined" &&
  window.matchMedia("(prefers-reduced-motion: reduce)").matches;

const getServerMotionPreference = () => false;

const transientDurations = {
  happy: 1500,
  empathetic: 1800,
  confused: 1500,
  success: 1450,
  error: 1200,
} as const;

export default function Companion() {
  const [context, dispatch] = useReducer(
    companionReducer,
    initialCompanionContext
  );
  const reducedMotion = useSyncExternalStore(
    subscribeToMotionPreference,
    getMotionPreference,
    getServerMotionPreference,
  );
  const avatarState = context.state === "confused"
    ? "confirming"
    : context.state === "happy" || context.state === "success"
      ? "celebrating"
      : context.state;

  useEffect(() => {
    return subscribeToCompanionEvents(dispatch);
  }, []);

  useEffect(() => {
    const duration = transientDurations[
      context.state as keyof typeof transientDurations
    ];
    if (!duration) return;
    const transitionId = context.transitionId;
    const timer = window.setTimeout(() => {
      dispatch({ type: "RETURN_TO_IDLE", transitionId });
    }, reducedMotion ? Math.min(duration, 650) : duration);
    return () => window.clearTimeout(timer);
  }, [context.state, context.transitionId, reducedMotion]);

  return (
    <div className="doit-companion" aria-label={`DoIt Buddy companion, ${context.state}`}>
      <div className={`companion-scene companion-scene--${context.state}`}>
        <div className="companion-aura" aria-hidden="true" />
        <MascotCanvas
          avatarState={avatarState}
          audioLevel={context.audioLevel}
          reducedMotion={reducedMotion}
        />
      </div>

      <div className="companion-status">
        <span className={`status-indicator status-indicator--${context.state}`} />
        <span aria-live="polite">{context.state}</span>
      </div>

      {context.announcement && (
        <div className="companion-announcement">
          <strong>{context.announcement.title}</strong>
          <p>{context.announcement.message}</p>

          <button
            onClick={() =>
              dispatch({ type: "ANNOUNCEMENT_DISMISSED" })
            }
            aria-label="Dismiss announcement"
          >
            ×
          </button>
        </div>
      )}
    </div>
  );
}
