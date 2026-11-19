import { cartState } from "./cart.js";
import { fieldMessage, money, showFieldMessage } from "./lib.js";

const DISCOUNT_CODE = "WELCOME10";
const DISCOUNT_RATE = 0.1;
const HANDOFF_MILLISECONDS = 1600;

export function checkout(root, { signal }) {
  const form = root.querySelector("form");
  const country = form.elements.shipping_country;
  const billing = form.querySelector("[data-billing]");
  const submit = form.querySelector("[data-checkout-submit]");
  const submitText = submit.querySelector("[data-submit-label]");
  const submitLabel = submitText.textContent;
  const notice = form.querySelector("[data-checkout-notice]");
  const summary = root.querySelector("[data-summary]");
  const summaryToggle = summary.querySelector("[data-summary-toggle]");
  const discountForm = summary.querySelector("[data-discount-form]");
  const discountInput = summary.querySelector("#discount_code");
  const discountError = summary.querySelector("[data-discount-error]");
  let subtotal = 0;
  let count = 0;
  let discounted = false;
  let busy = false;

  const set = (selector, text) => {
    for (const element of root.querySelectorAll(selector)) {
      element.textContent = text;
    }
  };

  const show = (selector, visible) => {
    for (const element of root.querySelectorAll(selector)) {
      element.hidden = !visible;
    }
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
    const message = fieldMessage(input);

    if (message === "" && input === country && deliveryPrice() === null) {
      return `We don't deliver to ${country.selectedOptions[0].textContent.trim()} yet.`;
    }
    return message;
  };

  const validate = (input) =>
    showFieldMessage(
      input,
      input.matches(":disabled") ? "" : messageFor(input),
    );

  const fieldOf = (target) => (target.closest("[data-field]") ? target : null);

  const applyCart = (cart) => {
    subtotal = cart.subtotal;
    count = cart.count;
    for (const line of summary.querySelectorAll("[data-summary-line]")) {
      const quantity = cart.quantities[line.dataset.summaryLine] ?? 0;

      line.hidden = quantity === 0;
      line.querySelector("[data-line-quantity]").textContent = quantity;
      line.querySelector("[data-line-total]").textContent = money(
        quantity * Number(line.dataset.price),
      );
    }
    render();
  };

  const applyDiscount = () => {
    discounted = discountInput.value.trim().toUpperCase() === DISCOUNT_CODE;
    discountError.hidden = discounted;
    discountInput.setAttribute("aria-invalid", !discounted);
    show("[data-discount-form]", !discounted);
    render();
  };

  form.addEventListener(
    "focusout",
    (event) => {
      const input = fieldOf(event.target);
      if (input) validate(input);
    },
    { signal },
  );

  form.addEventListener(
    "input",
    (event) => {
      const input = fieldOf(event.target);
      if (input?.getAttribute("aria-invalid") === "true") validate(input);
    },
    { signal },
  );

  form.addEventListener(
    "change",
    (event) => {
      if (event.target === country) validate(country);
      if (event.target.name === "billing_same") {
        billing.hidden = event.target.checked;
        billing.disabled = event.target.checked;
      }
      render();
    },
    { signal },
  );

  form.addEventListener(
    "submit",
    (event) => {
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

  summary.addEventListener(
    "click",
    (event) => {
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
    },
    { signal },
  );

  discountInput.addEventListener(
    "keydown",
    (event) => {
      if (event.key !== "Enter") return;
      event.preventDefault();
      applyDiscount();
    },
    { signal },
  );

  document.addEventListener("cart:change", (event) => applyCart(event.detail), {
    signal,
  });

  applyCart(cartState());
}
