"use client";

import type { CompanionEvent } from "./state-machine";

const EVENT_NAME = "doit:companion";

export function emitCompanionEvent(event: CompanionEvent) {
  if (typeof window === "undefined") return;

  window.dispatchEvent(
    new CustomEvent<CompanionEvent>(EVENT_NAME, {
      detail: event,
    })
  );
}

export function subscribeToCompanionEvents(
  callback: (event: CompanionEvent) => void
) {
  const handler = (event: Event) => {
    const customEvent = event as CustomEvent<CompanionEvent>;
    callback(customEvent.detail);
  };

  window.addEventListener(EVENT_NAME, handler);

  return () => {
    window.removeEventListener(EVENT_NAME, handler);
  };
}
