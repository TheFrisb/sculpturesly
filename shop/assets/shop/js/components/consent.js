import { readConsent, writeConsent } from "../core/consent.js";
import { delegate } from "../core/events.js";
import { lockPage, unlockPage } from "../core/page-lock.js";

export function consent(root, { signal }) {
  const purposes = root.dataset.consent.split(" ").filter(Boolean);
  const boxes = [...root.querySelectorAll("[data-consent-purpose]")];
  const steps = [...root.querySelectorAll("[data-consent-step]")];
  const isWall = !("consentQuiet" in root.dataset);

  const isAnswered = () => {
    const answers = readConsent();
    return purposes.every((purpose) => purpose in answers);
  };

  const mustAnswer = () => isWall && !isAnswered();

  const show = (step) => {
    for (const element of steps) {
      element.hidden = element.dataset.consentStep !== step;
    }
    root
      .querySelector(
        step === "manage" ? "[data-consent-purpose]" : "[data-consent-accept]",
      )
      ?.focus();
  };

  const open = (step) => {
    const answers = readConsent();
    for (const box of boxes) box.checked = answers[box.value] ?? true;
    root.setAttribute("closedby", mustAnswer() ? "none" : "closerequest");
    if (!root.open) {
      root.showModal();
      lockPage(root, { signal });
    }
    show(step);
  };

  const answer = (allowed) => {
    writeConsent(
      Object.fromEntries(
        purposes.map((purpose) => [purpose, allowed(purpose)]),
      ),
    );
    root.close();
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
  delegate(root, "click", "[data-consent-manage]", () => show("manage"), {
    signal,
  });
  delegate(root, "click", "[data-consent-back]", () => show("ask"), {
    signal,
  });
  delegate(document, "click", "[data-consent-open]", () => open("manage"), {
    signal,
  });
  root.addEventListener(
    "cancel",
    (event) => {
      if (mustAnswer()) event.preventDefault();
    },
    { signal },
  );
  root.addEventListener("close", () => unlockPage(root), { signal });
  document.addEventListener(
    "visibilitychange",
    () => {
      if (document.visibilityState !== "visible" || !root.open) return;
      if (isWall && isAnswered()) root.close();
    },
    { signal },
  );
  if (mustAnswer()) open("ask");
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
