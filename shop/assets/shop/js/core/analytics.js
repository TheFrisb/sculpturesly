import { readConsent } from "./consent.js";

const PURPOSE = "statistics";

export function capture(name, properties) {
  window.posthog?.capture?.(name, properties);
}

export function reportEvents() {
  for (const { name, properties } of readJson("analytics-events") ?? []) {
    capture(name, properties);
  }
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
  document.addEventListener("analytics:ready", (event) => {
    applyConsent(event.detail.posthog);
    syncUser(event.detail.posthog);
  });
  document.addEventListener("consent:change", () => {
    applyConsent(window.posthog);
    syncUser(window.posthog);
  });
}

function syncUser(posthog) {
  if (posthog?.get_explicit_consent_status?.() !== "granted") return;
  const user = readJson("posthog-config")?.user ?? "";
  const current = posthog.get_distinct_id();
  if (
    posthog.get_property("$user_state") === "identified" &&
    current !== user
  ) {
    posthog.reset();
    applyConsent(posthog);
  }
  if (user && current !== user) posthog.identify(user);
}

function readJson(id) {
  const element = document.getElementById(id);
  return element ? JSON.parse(element.textContent) : null;
}

function applyConsent(posthog) {
  const answer = readConsent()[PURPOSE];
  if (answer === undefined || !posthog) return;
  const status = posthog.get_explicit_consent_status?.();
  if (answer && status !== "granted") posthog.opt_in_capturing();
  if (!answer && status !== "denied") posthog.opt_out_capturing();
}
