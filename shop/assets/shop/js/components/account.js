const OUTCOME = "[data-account-focus]:not([hidden]), [aria-invalid=true]";

export function account(root, { signal }) {
  const region = (event) => {
    const target = event.detail.ctx?.target;
    return target instanceof Element && root.contains(target) ? target : null;
  };

  const focusOutcome = (event) => {
    region(event)?.querySelector(OUTCOME)?.focus();
  };

  const showFailure = (event) => {
    const notice = region(event)?.querySelector("[data-account-notice]");
    if (!notice) return;
    const message = document.createElement("p");

    message.className = "font-medium";
    message.textContent = notice.dataset.failure;
    notice.replaceChildren(message);
    notice.hidden = false;
    notice.focus();
  };

  root.addEventListener(
    "click",
    (event) => {
      const close = event.target.closest("[data-account-close]");
      if (close) close.closest("details").open = false;
    },
    { signal },
  );

  document.addEventListener("htmx:after:swap", focusOutcome, { signal });
  document.addEventListener("htmx:error", showFailure, { signal });
  document.addEventListener("htmx:response:error", showFailure, { signal });
}
