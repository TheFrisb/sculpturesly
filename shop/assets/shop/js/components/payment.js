import { lockPage, unlockPage } from "../core/page-lock.js";
import { tokenColors, tokenValue } from "../core/tokens.js";

const ACTION = "payment:action";
const TOKEN_FIELD = "confirmation_token";
const LOAD_TIMEOUT = 20000;
const SETTLED = ["succeeded", "processing", "requires_capture"];
const REDUCED_MOTION = window.matchMedia("(prefers-reduced-motion: reduce)");
const LAYOUT = {
  type: "accordion",
  radios: "always",
  spacedAccordionItems: false,
  defaultCollapsed: false,
};
const COLORS = [
  "--color-card",
  "--color-foreground",
  "--color-muted",
  "--color-muted-foreground",
  "--color-input",
  "--color-line-strong",
  "--color-destructive",
];

let library;

function load(url) {
  library ??= new Promise((resolve, reject) => {
    if (window.Stripe) {
      resolve(window.Stripe);
      return;
    }
    const script = document.createElement("script");
    let timer = 0;
    let isSettled = false;
    const settle = (problem) => {
      if (isSettled) return;
      isSettled = true;
      clearTimeout(timer);
      if (!problem && window.Stripe) {
        resolve(window.Stripe);
        return;
      }
      script.remove();
      library = undefined;
      reject(new Error(problem ?? "The payment script did not start."));
    };

    script.src = url;
    script.async = true;
    script.addEventListener("load", () => settle(), { once: true });
    script.addEventListener(
      "error",
      () => settle("The payment script did not load."),
      { once: true },
    );
    timer = setTimeout(
      () => settle("The payment script took too long."),
      LOAD_TIMEOUT,
    );
    document.head.append(script);
  });
  return library;
}

function destination(outcome, { done, failed }) {
  return !outcome?.error && SETTLED.includes(outcome?.paymentIntent?.status)
    ? done
    : failed;
}

function appearance(root) {
  const colors = tokenColors(root, COLORS, { over: "--color-card" });
  const card = colors["--color-card"];
  const text = colors["--color-foreground"];
  const quiet = colors["--color-muted-foreground"];
  const wash = colors["--color-muted"];
  const outline = colors["--color-input"];
  const rule = colors["--color-line-strong"];
  const danger = colors["--color-destructive"];
  const ring = text ? `0 0 0 1px ${text}` : undefined;

  return {
    theme: "stripe",
    labels: "above",
    variables: {
      fontFamily: tokenValue(root, "--font-body") || undefined,
      fontSizeBase: "16px",
      fontSizeSm: "14px",
      fontSizeXs: "12px",
      fontWeightNormal: "400",
      fontWeightMedium: "500",
      fontLineHeight: "1.5",
      spacingUnit: "4px",
      gridRowSpacing: "20px",
      gridColumnSpacing: "16px",
      borderRadius: "2px",
      colorPrimary: text,
      colorBackground: card,
      colorText: text,
      colorTextSecondary: quiet,
      colorTextPlaceholder: quiet,
      colorDanger: danger,
      iconColor: quiet,
      iconCardErrorColor: danger,
      iconCardCvcErrorColor: danger,
    },
    rules: {
      ".Input": {
        padding: "14px 16px",
        border: `1px solid ${outline ?? "currentColor"}`,
        boxShadow: "none",
        transition: "border-color 150ms, box-shadow 150ms",
      },
      ".Input:focus": { borderColor: text, boxShadow: ring, outline: "none" },
      ".Input--invalid": {
        borderColor: danger,
        boxShadow: danger ? `0 0 0 1px ${danger}` : undefined,
      },
      ".Label": { marginBottom: "8px", fontWeight: "500", color: text },
      ".Error": { marginTop: "8px", fontSize: "12px" },
      ".Block": { borderColor: rule, boxShadow: "none" },
      ".AccordionItem": {
        padding: "18px 20px",
        borderColor: rule,
        boxShadow: "none",
        fontWeight: "500",
      },
      ".AccordionItem:hover": { color: text },
      ".AccordionItem--selected": { borderColor: text, color: text },
      ".Tab": {
        padding: "14px 16px",
        border: `1px solid ${rule ?? "currentColor"}`,
        boxShadow: "none",
      },
      ".Tab:hover": { backgroundColor: wash, color: text },
      ".Tab:focus": { borderColor: text, boxShadow: ring, outline: "none" },
      ".Tab--selected": { borderColor: text, boxShadow: ring, color: text },
      ".Tab--selected:focus": { borderColor: text, boxShadow: ring },
      ".TabIcon--selected": { fill: text },
      ".CheckboxInput": { borderColor: outline, boxShadow: "none" },
      ".CheckboxInput--checked": { backgroundColor: text, borderColor: text },
      ".RadioIcon": { width: "18px" },
      ".RadioIconOuter": { stroke: outline },
      ".RadioIconOuter--checked": { stroke: text },
      ".RadioIconInner": { r: "22", fill: text },
    },
  };
}

function fonts(root) {
  return [
    {
      family: "Inter",
      src: `url(${new URL(root.dataset.paymentFont, window.location.href).href})`,
      weight: "400 600",
      display: "swap",
    },
  ];
}

export function payment(root, { signal }) {
  const form = root.closest("form");
  const section = root.closest("[data-payment-section]");
  const mountNode = root.querySelector("[data-payment-mount]");
  let stripe = null;
  let elements = null;
  let element = null;
  let amount = 0;
  let token = "";
  let starting = null;
  let isPaying = false;
  let isSent = false;
  let isApproving = false;

  const due = () =>
    Number(form.querySelector("[data-payment-amount]")?.value) || 0;

  const field = (name) => form.elements[name]?.value.trim() ?? "";

  const present = (values) =>
    Object.fromEntries(
      Object.entries(values).filter(([, value]) => value !== ""),
    );

  const billing = () => {
    const part = form.elements.billing_same.checked ? "shipping" : "billing";

    return present({
      name: `${field(`${part}_first_name`)} ${field(`${part}_last_name`)}`.trim(),
      email: field("email"),
      phone: field("phone"),
      address: present({
        line1: field(`${part}_address`),
        line2: field(`${part}_address_2`),
        city: field(`${part}_city`),
        postal_code: field(`${part}_postcode`),
        country: field(`${part}_country`),
      }),
    });
  };

  const showError = (message, { focus = false } = {}) => {
    const error = root.querySelector("[data-payment-error]");

    error.textContent = message;
    error.hidden = message === "";
    if (message && focus) error.focus();
  };

  const fail = () => {
    element?.destroy();
    element = null;
    elements = null;
    mountNode.toggleAttribute("data-ready", true);
    showError(root.dataset.paymentFailure);
  };

  const create = (options) => {
    try {
      return stripe.elements({ ...options, fonts: fonts(root) });
    } catch {
      return stripe.elements(options);
    }
  };

  const open = async () => {
    try {
      const Stripe = await load(root.dataset.paymentScript);

      if (signal.aborted || due() === 0) return;
      amount = due();
      stripe = Stripe(root.dataset.paymentKey);
      elements = create({
        mode: "payment",
        amount,
        currency: root.dataset.paymentCurrency,
        locale: "en",
        appearance: appearance(root),
      });
      element = elements.create("payment", {
        layout: LAYOUT,
        wallets: { link: "never" },
        fields: {
          billingDetails: {
            name: "never",
            email: "never",
            phone: "never",
            address: "if_required",
          },
        },
      });
      element.on("ready", () => mountNode.toggleAttribute("data-ready", true));
      element.on("loaderror", fail);
      element.mount(mountNode);
    } catch (error) {
      fail();
      reportError(error);
    }
  };

  const start = () => {
    if (elements || due() === 0) return Promise.resolve();
    starting ??= open().finally(() => {
      starting = null;
    });
    return starting;
  };

  const update = async () => {
    const next = due();

    if (section) section.hidden = next === 0;
    if (next === 0) return;
    if (!elements) {
      await start();
      return;
    }
    if (next === amount) return;
    await elements.update({ amount: next });
    amount = next;
  };

  const sync = async () => {
    try {
      await update();
    } catch (error) {
      showError(root.dataset.paymentErrorText);
      reportError(error);
    }
  };

  const buttons = () => form.querySelectorAll("[data-checkout-submit]");

  const begin = () => {
    isPaying = true;
    lockPage(root, { inert: true, signal });
    form.classList.add("htmx-request");
    for (const button of buttons()) {
      if (button.disabled) continue;
      button.disabled = true;
      button.setAttribute("aria-busy", "true");
    }
  };

  const settle = () => {
    if (!isPaying) return;
    isPaying = false;
    token = "";
    unlockPage(root);
    form.classList.remove("htmx-request");
    for (const button of buttons()) {
      if (button.getAttribute("aria-busy") !== "true") continue;
      button.removeAttribute("aria-busy");
      button.disabled = false;
      if (document.activeElement === document.body) {
        button.focus({ preventScroll: true });
      }
    }
  };

  const release = () => {
    if (signal.aborted || !form.isConnected || !token) {
      settle();
      return;
    }
    isSent = false;
    form.requestSubmit();
    if (!isSent) settle();
  };

  const hold = async () => {
    begin();
    showError("");
    try {
      await start();
      if (!elements) {
        showError(root.dataset.paymentFailure, { focus: true });
        return;
      }
      if (due() !== amount) await update();
      const { error: invalid } = await elements.submit();

      if (invalid) {
        if (invalid.type === "validation_error") {
          mountNode.scrollIntoView({
            block: "center",
            behavior: REDUCED_MOTION.matches ? "auto" : "smooth",
          });
        } else {
          showError(invalid.message ?? root.dataset.paymentErrorText, {
            focus: true,
          });
        }
        return;
      }
      const { error, confirmationToken } = await stripe.createConfirmationToken(
        {
          elements,
          params: { payment_method_data: { billing_details: billing() } },
        },
      );

      if (error) {
        showError(error.message ?? root.dataset.paymentErrorText, {
          focus: true,
        });
        return;
      }
      token = confirmationToken.id;
    } catch (error) {
      showError(root.dataset.paymentErrorText, { focus: true });
      reportError(error);
    } finally {
      release();
    }
  };

  const approve = async (event) => {
    let outcome;

    if (isApproving) return;
    isApproving = true;
    isPaying = true;
    unlockPage(root);
    form.classList.add("htmx-request");
    for (const button of buttons()) button.disabled = true;
    try {
      outcome = await stripe.handleNextAction({
        clientSecret: event.detail.secret,
      });
    } catch {
      outcome = null;
    }
    window.location.assign(destination(outcome, event.detail));
  };

  const isLeaving = ({ hx }) =>
    Boolean(
      hx?.redirect ||
      hx?.refresh ||
      hx?.location ||
      hx?.trigger?.includes(ACTION),
    );

  const finish = (event) => {
    const { ctx } = event.detail;

    if (ctx?.sourceElement !== form || isApproving || isLeaving(ctx)) return;
    settle();
  };

  document.addEventListener(
    "htmx:config:request",
    (event) => {
      const { ctx } = event.detail;

      if (ctx.sourceElement !== form) return;
      if (isPaying && !token) {
        event.preventDefault();
        return;
      }
      if (event.defaultPrevented || due() === 0) return;
      if (token) {
        ctx.request.body.set(TOKEN_FIELD, token);
        token = "";
        return;
      }
      event.preventDefault();
      hold();
    },
    { signal },
  );

  form.addEventListener(
    "htmx:before:request",
    (event) => {
      if (event.detail.ctx.sourceElement === form) isSent = true;
    },
    { signal },
  );
  form.addEventListener("htmx:after:request", finish, { signal });
  form.addEventListener("htmx:error", finish, { signal });
  form.addEventListener("htmx:finally:request", finish, { signal });
  document.addEventListener("htmx:after:swap", sync, { signal });
  document.body.addEventListener(ACTION, approve, { signal });
  signal.addEventListener("abort", () => element?.destroy());

  start();
}

export function paymentResume(root, { signal }) {
  const button = root.querySelector("[data-payment-resume-start]");
  const error = root.querySelector("[data-payment-resume-error]");
  let isRunning = false;

  const run = async () => {
    let Stripe;
    let outcome;

    if (isRunning) return;
    isRunning = true;
    button.disabled = true;
    error.hidden = true;
    try {
      Stripe = await load(root.dataset.paymentScript);
    } catch (problem) {
      if (signal.aborted) return;
      error.textContent = root.dataset.paymentFailure;
      error.hidden = false;
      button.disabled = false;
      isRunning = false;
      reportError(problem);
      return;
    }
    if (signal.aborted) return;
    try {
      outcome = await Stripe(root.dataset.paymentKey).handleNextAction({
        clientSecret: root.dataset.paymentSecret,
      });
    } catch {
      outcome = null;
    }
    if (signal.aborted) return;
    window.location.assign(
      destination(outcome, {
        done: root.dataset.paymentDone,
        failed: root.dataset.paymentFailed,
      }),
    );
  };

  button.addEventListener("click", run, { signal });
  run();
}
