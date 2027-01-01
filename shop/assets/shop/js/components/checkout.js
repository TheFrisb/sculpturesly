import { onRequestFailure } from "../core/events.js";
import { showNotice } from "../core/notice.js";

export function checkout(root, { signal }) {
  const form = root.querySelector("[data-checkout-form]");
  const summary = root.querySelector("[data-summary]");
  const summaryToggle = summary.querySelector("[data-summary-toggle]");

  const showFailure = (event) => {
    if (!root.contains(event.detail.ctx?.sourceElement)) return;
    const notice = form.querySelector("[data-checkout-notice]");
    const { failure, failurePayment } = notice.dataset;

    event.stopPropagation();
    showNotice(
      notice,
      event.detail.ctx.sourceElement === form ? failurePayment : failure,
    );
  };

  const focusOutcome = (event) => {
    if (event.detail.ctx?.sourceElement !== form) return;
    const outcome =
      form.querySelector("[data-checkout-notice]:not([hidden])") ??
      form.querySelector("[data-payment-error]:not([hidden])") ??
      form.querySelector("[aria-invalid=true]");

    outcome?.focus();
  };

  const keepDiscountFocus = (event) => {
    if (!summary.contains(event.detail.ctx?.target)) return;
    if (document.activeElement !== document.body) return;
    summary.querySelector("[data-discount-focus]")?.focus();
  };

  form.addEventListener(
    "change",
    (event) => {
      if (event.target.name !== "billing_same") return;
      const billing = form.querySelector("[data-billing]");

      billing.hidden = event.target.checked;
      billing.disabled = event.target.checked;
    },
    { signal },
  );

  summaryToggle.addEventListener(
    "click",
    () => {
      const open = summary.toggleAttribute("data-open");

      summaryToggle.setAttribute("aria-expanded", open);
      summary.querySelector("[data-summary-label]").textContent = open
        ? "Hide order summary"
        : "Show order summary";
    },
    { signal },
  );

  window.addEventListener(
    "pageshow",
    (event) => {
      if (event.persisted) window.location.reload();
    },
    { signal },
  );

  document.addEventListener("htmx:after:swap", focusOutcome, { signal });
  document.addEventListener("htmx:after:swap", keepDiscountFocus, { signal });
  onRequestFailure(document, showFailure, { signal });
}
