import { readConsent, writeConsent } from "../core/consent.js";
import { delegate } from "../core/events.js";
import { noteLanding } from "../core/landing.js";

export function consentSwitches(root, { signal }) {
  const switches = [...root.querySelectorAll("[data-consent-switch]")];
  const status = root.querySelector("[data-consent-status]");
  const purposeOf = (button) => button.dataset.consentSwitch;
  const nameOf = (button) => button.dataset.consentFor;

  const paint = (hasSaved) => {
    const answers = readConsent();
    const isAnswered = switches.every((button) => purposeOf(button) in answers);
    for (const button of switches) {
      const isOn = answers[purposeOf(button)] === true;
      button.setAttribute("aria-checked", String(isOn));
      button.querySelector("[data-consent-word]").textContent = isOn
        ? "On"
        : "Off";
      for (const group of document.querySelectorAll("[data-consent-group]")) {
        if (group.dataset.consentGroup === nameOf(button)) {
          group.toggleAttribute("data-consent-allowed", isOn);
        }
      }
    }
    const list = switches
      .map((button) => {
        const isOn = answers[purposeOf(button)] === true;
        return `${nameOf(button)} ${isOn ? "on" : "off"}`;
      })
      .join(", ");
    status.textContent = !isAnswered
      ? "You have not answered yet, so nothing here is on."
      : `${hasSaved ? "Saved" : "Your present answer"}: ${list}.`;
  };

  const save = (allowed) => {
    writeConsent(
      Object.fromEntries(
        switches.map((button) => [purposeOf(button), allowed(button)]),
      ),
    );
    paint(true);
    if (switches.some(allowed)) noteLanding(root.dataset.consentLanding);
  };

  delegate(
    root,
    "click",
    "[data-consent-switch]",
    (event, pressed) =>
      save(
        (button) =>
          (button.getAttribute("aria-checked") === "true") !==
          (button === pressed),
      ),
    { signal },
  );
  delegate(
    root,
    "click",
    "[data-consent-all]",
    (event, pressed) => save(() => pressed.dataset.consentAll === "true"),
    { signal },
  );
  document.addEventListener("consent:change", () => paint(true), { signal });
  document.addEventListener(
    "visibilitychange",
    () => {
      if (document.visibilityState === "visible") paint(false);
    },
    { signal },
  );
  paint(false);
}
