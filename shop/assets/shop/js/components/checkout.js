export function checkout(root, { signal }) {
  const form = root.querySelector("[data-checkout-form]");
  const summary = root.querySelector("[data-summary]");
  const summaryToggle = summary.querySelector("[data-summary-toggle]");

  const showFailure = (event) => {
    if (!root.contains(event.detail.ctx?.sourceElement)) return;
    const notice = form.querySelector("[data-checkout-notice]");
    const message = document.createElement("p");

    message.className = "font-medium";
    message.textContent =
      event.detail.ctx.sourceElement === form
        ? notice.dataset.failurePayment
        : notice.dataset.failure;
    notice.replaceChildren(message);
    notice.hidden = false;
    notice.focus();
  };

  const focusOutcome = (event) => {
    if (event.detail.ctx?.sourceElement !== form) return;
    const outcome =
      form.querySelector("[data-checkout-notice]:not([hidden])") ??
      form.querySelector("[data-payment-error]:not([hidden])") ??
      form.querySelector("[aria-invalid=true]");

    outcome?.focus();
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
  document.addEventListener("htmx:error", showFailure, { signal });
  document.addEventListener("htmx:response:error", showFailure, { signal });
}
