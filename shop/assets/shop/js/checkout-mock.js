const checkout = document.querySelector("[data-checkout]");

if (checkout) {
  const DISCOUNT_CODE = "WELCOME10";
  const DISCOUNT_RATE = 0.1;
  const HANDOFF_MILLISECONDS = 1600;
  const form = checkout.querySelector("form");
  const country = form.elements.shipping_country;
  const billing = form.querySelector("[data-billing]");
  const submit = form.querySelector("[data-checkout-submit]");
  const submitText = submit.querySelector("[data-submit-label]");
  const submitLabel = submitText.textContent;
  const notice = form.querySelector("[data-checkout-notice]");
  const summary = checkout.querySelector("[data-summary]");
  const summaryToggle = summary.querySelector("[data-summary-toggle]");
  const discountForm = summary.querySelector("[data-discount-form]");
  const discountInput = summary.querySelector("#discount_code");
  const discountError = summary.querySelector("[data-discount-error]");
  let subtotal = 0;
  let count = 0;
  let discounted = false;
  let busy = false;

  const money = (amount) =>
    `${amount.toLocaleString("en", { minimumFractionDigits: 2, maximumFractionDigits: 2 })} EUR`;
  const set = (selector, text) => {
    checkout.querySelectorAll(selector).forEach((element) => {
      element.textContent = text;
    });
  };
  const show = (selector, visible) => {
    checkout.querySelectorAll(selector).forEach((element) => {
      element.hidden = !visible;
    });
  };

  const deliveryPrice = () => {
    const price = country.selectedOptions[0].dataset.price;
    return price ? Number(price) : null;
  };

  const render = () => {
    const delivery = deliveryPrice();
    const discount = discounted ? subtotal * DISCOUNT_RATE : 0;

    set("[data-checkout-subtotal]", money(subtotal));
    set("[data-checkout-discount]", `−${money(discount)}`);
    set("[data-discount-code]", DISCOUNT_CODE);
    set(
      "[data-checkout-delivery]",
      delivery === null ? "Enter your country" : money(delivery),
    );
    set("[data-checkout-total]", money(subtotal - discount + (delivery ?? 0)));
    set("[data-method-price]", delivery === null ? "" : money(delivery));
    set("[data-method-days]", country.selectedOptions[0].dataset.days ?? "");
    show("[data-discount-row]", discounted);
    show("[data-discount-toggle]", !discounted && discountForm.hidden);
    show("[data-method]", delivery !== null);
    show("[data-method-placeholder]", delivery === null);
    show("[data-checkout-empty]", count === 0);
    submit.disabled = busy || count === 0;
    submitText.textContent = busy ? "One moment…" : submitLabel;
  };

  const messageFor = (input) => {
    if (input.validity.valueMissing) return input.dataset.missing;
    if (!input.validity.valid) {
      return input.dataset.invalid ?? input.dataset.missing;
    }
    if (input === country && deliveryPrice() === null) {
      return `We don't deliver to ${country.selectedOptions[0].textContent.trim()} yet.`;
    }
    return "";
  };

  const validate = (input) => {
    const error = input.closest("[data-field]").querySelector("[data-error]");
    const message = input.matches(":disabled") ? "" : messageFor(input);

    error.textContent = message;
    error.hidden = message === "";
    input.setAttribute("aria-invalid", message === "" ? "false" : "true");
    return message === "";
  };

  const fieldOf = (target) => (target.closest("[data-field]") ? target : null);

  form.addEventListener("focusout", (event) => {
    const input = fieldOf(event.target);
    if (input) validate(input);
  });

  form.addEventListener("input", (event) => {
    const input = fieldOf(event.target);
    if (input?.getAttribute("aria-invalid") === "true") validate(input);
  });

  form.addEventListener("change", (event) => {
    if (event.target === country) validate(country);
    if (event.target.name === "billing_same") {
      billing.hidden = event.target.checked;
      billing.disabled = event.target.checked;
    }
    render();
  });

  form.addEventListener("submit", (event) => {
    event.preventDefault();
    const invalid = [
      ...form.querySelectorAll("[data-field] :is(input, select)"),
    ].filter((input) => !validate(input));

    if (invalid.length > 0) {
      invalid[0].focus();
      return;
    }
    busy = true;
    notice.hidden = true;
    render();
    setTimeout(() => {
      busy = false;
      notice.hidden = false;
      render();
      notice.focus();
    }, HANDOFF_MILLISECONDS);
  });

  summaryToggle.addEventListener("click", () => {
    const open = summary.toggleAttribute("data-open");
    summaryToggle.setAttribute("aria-expanded", open);
    summary.querySelector("[data-summary-label]").textContent = open
      ? "Hide order summary"
      : "Show order summary";
  });

  const applyDiscount = () => {
    discounted = discountInput.value.trim().toUpperCase() === DISCOUNT_CODE;
    discountError.hidden = discounted;
    discountInput.setAttribute("aria-invalid", !discounted);
    show("[data-discount-form]", !discounted);
    render();
  };

  summary.addEventListener("click", (event) => {
    if (event.target.closest("[data-discount-toggle]")) {
      show("[data-discount-form]", true);
      show("[data-discount-toggle]", false);
      discountInput.focus();
    } else if (event.target.closest("[data-discount-apply]")) {
      applyDiscount();
    } else if (event.target.closest("[data-discount-remove]")) {
      discounted = false;
      discountInput.value = "";
      discountInput.removeAttribute("aria-invalid");
      render();
    }
  });

  discountInput.addEventListener("keydown", (event) => {
    if (event.key !== "Enter") return;
    event.preventDefault();
    applyDiscount();
  });

  document.addEventListener("cart:change", (event) => {
    subtotal = event.detail.subtotal;
    count = event.detail.count;
    summary.querySelectorAll("[data-summary-line]").forEach((line) => {
      const quantity = event.detail.quantities[line.dataset.summaryLine] ?? 0;
      line.hidden = quantity === 0;
      line.querySelector("[data-line-quantity]").textContent = quantity;
      line.querySelector("[data-line-total]").textContent = money(
        quantity * Number(line.dataset.price),
      );
    });
    render();
  });

  render();
}
