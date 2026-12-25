import { readConsent } from "./consent.js";
import { readJson } from "./json.js";

const PURPOSE = "statistics";
const REPEATED_EVENTS = ["product_viewed", "story_viewed"];

const waiting = [];

export function capture(name, properties) {
  const posthog = window.posthog;
  if (posthog?.capture) posthog.capture(name, properties);
  else if (posthog) waiting.push({ name, properties });
}

export function reportEvents() {
  const events = readJson("analytics-events") ?? [];
  const views = events.filter(({ name }) => REPEATED_EVENTS.includes(name));

  for (const { name, properties } of events) capture(name, properties);
  document.addEventListener("analytics:capture", (event) => {
    for (const { name, properties } of event.detail.events ?? []) {
      capture(name, properties);
    }
  });
  document.addEventListener("htmx:config:request", (event) => {
    const posthog = window.posthog;
    if (!isAllowed(posthog)) return;
    const headers = event.detail.ctx.request.headers;
    headers["X-PostHog-Distinct-Id"] = posthog.get_distinct_id();
    headers["X-PostHog-Session-Id"] = posthog.get_session_id();
  });
  document.addEventListener("analytics:ready", (event) => {
    const { posthog } = event.detail;
    applyConsent(posthog);
    syncUser(posthog);
    for (const { name, properties } of waiting.splice(0)) {
      posthog.capture(name, properties);
    }
    if (isAllowed(posthog)) views.length = 0;
  });
  document.addEventListener("consent:change", () => {
    const posthog = window.posthog;
    applyConsent(posthog);
    syncUser(posthog);
    if (!isAllowed(posthog)) return;
    for (const { name, properties } of views.splice(0)) {
      capture(name, { ...properties, is_after_consent: true });
    }
  });
}

function isAllowed(posthog) {
  return posthog?.get_explicit_consent_status?.() === "granted";
}

function syncUser(posthog) {
  if (!isAllowed(posthog)) return;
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

function applyConsent(posthog) {
  const answer = readConsent()[PURPOSE];
  const status = posthog?.get_explicit_consent_status?.();
  if (answer === undefined || !status) return;
  if (answer && status !== "granted") posthog.opt_in_capturing();
  if (!answer && status !== "denied") posthog.opt_out_capturing();
}
