import { delegate } from "../core/events.js";

export function consent(root, { signal }) {
  const setOpen = (open) => root.toggleAttribute("data-open", open);

  const ask = (status) => {
    if (status === "pending") setOpen(true);
  };

  const answer = (accepted) => {
    if (accepted) window.posthog.opt_in_capturing();
    else window.posthog.opt_out_capturing();
    setOpen(false);
  };

  delegate(root, "click", "[data-consent-accept]", () => answer(true), {
    signal,
  });
  delegate(root, "click", "[data-consent-decline]", () => answer(false), {
    signal,
  });
  delegate(document, "click", "[data-consent-open]", () => setOpen(true), {
    signal,
  });
  document.addEventListener(
    "analytics:ready",
    (event) => ask(event.detail.consent),
    { signal },
  );
  ask(window.posthog?.get_explicit_consent_status?.());
}
