import { delegate, onRequestFailure } from "../core/events.js";
import { showNotice } from "../core/notice.js";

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
    event.stopPropagation();
    showNotice(notice, notice.dataset.failure);
  };

  delegate(
    root,
    "click",
    "[data-account-close]",
    (event, close) => {
      close.closest("details").open = false;
    },
    { signal },
  );

  document.addEventListener("htmx:after:swap", focusOutcome, { signal });
  onRequestFailure(document, showFailure, { signal });
}
