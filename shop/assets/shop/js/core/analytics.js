import { readConsent } from "./consent.js";

const PURPOSE = "statistics";

export function capture(name, properties) {
  window.posthog?.capture?.(name, properties);
}

export function reportEvents() {
  document.addEventListener("analytics:capture", (event) => {
    for (const { name, properties } of event.detail.events ?? []) {
      capture(name, properties);
    }
  });
  document.addEventListener("htmx:config:request", (event) => {
    const posthog = window.posthog;
    if (posthog?.get_explicit_consent_status?.() !== "granted") return;
    const headers = event.detail.ctx.request.headers;
    headers["X-PostHog-Distinct-Id"] = posthog.get_distinct_id();
    headers["X-PostHog-Session-Id"] = posthog.get_session_id();
  });
  document.addEventListener("analytics:ready", (event) =>
    applyConsent(event.detail.posthog),
  );
  document.addEventListener("consent:change", () =>
    applyConsent(window.posthog),
  );
}

function applyConsent(posthog) {
  const answer = readConsent()[PURPOSE];
  if (answer === undefined || !posthog) return;
  const status = posthog.get_explicit_consent_status?.();
  if (answer && status !== "granted") posthog.opt_in_capturing();
  if (!answer && status !== "denied") posthog.opt_out_capturing();
}
