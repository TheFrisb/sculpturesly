import { tokenColors, tokenValue } from "../core/tokens.js";

const ACTION = "payment:action";
const TOKEN_FIELD = "confirmation_token";
const LOAD_TIMEOUT = 20000;
const SETTLED = ["succeeded", "processing", "requires_capture"];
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

function load() {
  library ??= new Promise((resolve, reject) => {
    const script = document.querySelector("[data-payment-script]");

    if (window.Stripe) {
      resolve(window.Stripe);
      return;
    }
    if (!script) {
      reject(new Error("The payment script is missing from the page."));
      return;
    }
    script.addEventListener("load", () => resolve(window.Stripe), {
      once: true,
    });
    script.addEventListener("error", reject, { once: true });
    setTimeout(
      () => (window.Stripe ? resolve(window.Stripe) : reject(new Error())),
      LOAD_TIMEOUT,
    );
  });
  return library;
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
  let isStarting = false;
  let isHeld = false;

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

  const showError = (message) => {
    const error = root.querySelector("[data-payment-error]");

    error.textContent = message;
    error.hidden = message === "";
    if (message) error.focus();
  };

  const fail = () => {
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

  const start = async () => {
    if (elements || isStarting || due() === 0) return;
    isStarting = true;
    try {
      const Stripe = await load();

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
      elements = null;
      fail();
      reportError(error);
    } finally {
      isStarting = false;
    }
  };

  const sync = async () => {
    const next = due();

    if (section) section.hidden = next === 0;
    if (next === 0) return;
    if (!elements) {
      await start();
      return;
    }
    if (next === amount) return;
    amount = next;
    await elements.update({ amount });
  };

  const release = (submitter) => {
    isHeld = false;
    if (!form.isConnected) return;
    if (!token) {
      form.classList.remove("htmx-request");
      return;
    }
    form.requestSubmit(submitter?.form === form ? submitter : undefined);
  };

  const hold = async (submitter) => {
    isHeld = true;
    form.classList.add("htmx-request");
    showError("");
    try {
      if (!elements) throw new Error("The payment form has not loaded.");
      if (due() !== amount) await sync();
      const { error: invalid } = await elements.submit();

      if (invalid) {
        mountNode.scrollIntoView({ block: "center", behavior: "smooth" });
        return;
      }
      const { error, confirmationToken } = await stripe.createConfirmationToken(
        {
          elements,
          params: { payment_method_data: { billing_details: billing() } },
        },
      );

      if (error) {
        showError(error.message ?? root.dataset.paymentFailure);
        return;
      }
      token = confirmationToken.id;
    } catch (error) {
      showError(root.dataset.paymentFailure);
      reportError(error);
    } finally {
      release(submitter);
    }
  };

  const approve = async (event) => {
    const { secret, done, failed } = event.detail;
    const button = form.querySelector("[data-checkout-submit]");
    let outcome;

    form.classList.add("htmx-request");
    if (button) button.disabled = true;
    try {
      outcome = await stripe.handleNextAction({ clientSecret: secret });
    } catch {
      outcome = {};
    }
    window.location.assign(
      !outcome.error && SETTLED.includes(outcome.paymentIntent?.status)
        ? done
        : failed,
    );
  };

  form.addEventListener(
    "htmx:config:request",
    (event) => {
      const { ctx } = event.detail;

      if (ctx.sourceElement !== form || event.defaultPrevented) return;
      if (due() === 0) return;
      if (token) {
        ctx.request.body.set(TOKEN_FIELD, token);
        token = "";
        return;
      }
      event.preventDefault();
      if (!isHeld) hold(ctx.request.submitter);
    },
    { signal },
  );

  document.addEventListener("htmx:after:swap", sync, { signal });
  document.body.addEventListener(ACTION, approve, { signal });
  signal.addEventListener("abort", () => element?.destroy());

  start();
}
