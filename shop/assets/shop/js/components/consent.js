import { readConsent, writeConsent } from "../core/consent.js";
import { delegate } from "../core/events.js";

export function consent(root, { signal }) {
  const purposes = root.dataset.consent.split(" ").filter(Boolean);
  const boxes = [...root.querySelectorAll("[data-consent-purpose]")];

  const fill = () => {
    const answers = readConsent();
    const hadStatistics =
      window.posthog?.get_explicit_consent_status?.() === "granted";
    for (const box of boxes) {
      box.checked =
        answers[box.value] ?? (box.value === "statistics" && hadStatistics);
    }
  };

  const setOpen = (open) => {
    if (open) fill();
    root.toggleAttribute("data-open", open);
  };

  const ask = () => {
    const answers = readConsent();
    if (purposes.some((purpose) => !(purpose in answers))) setOpen(true);
  };

  const answer = (allowed) => {
    writeConsent(
      Object.fromEntries(
        purposes.map((purpose) => [purpose, allowed(purpose)]),
      ),
    );
    setOpen(false);
    if (purposes.some(allowed)) noteLanding(root.dataset.consentLanding);
  };

  delegate(root, "click", "[data-consent-accept]", () => answer(() => true), {
    signal,
  });
  delegate(root, "click", "[data-consent-decline]", () => answer(() => false), {
    signal,
  });
  delegate(
    root,
    "click",
    "[data-consent-save]",
    () =>
      answer((purpose) =>
        boxes.some((box) => box.value === purpose && box.checked),
      ),
    { signal },
  );
  delegate(document, "click", "[data-consent-open]", () => setOpen(true), {
    signal,
  });
  document.addEventListener("analytics:ready", fill, { signal });
  ask();
}

function noteLanding(url) {
  const tagged = [...new URLSearchParams(location.search).keys()].some((key) =>
    key.startsWith("utm_"),
  );
  if (!url || (!tagged && !document.referrer)) return;
  const token = document.cookie
    .split("; ")
    .find((entry) => entry.startsWith("csrftoken="))
    ?.slice("csrftoken=".length);
  if (!token) return;
  fetch(url, {
    method: "POST",
    headers: { "X-CSRFToken": token },
    body: new URLSearchParams({
      url: location.href,
      referrer: document.referrer,
    }),
    keepalive: true,
  }).catch(() => {});
}
