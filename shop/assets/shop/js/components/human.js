import { loadLibrary } from "../core/library.js";

const SCRIPT =
  "https://challenges.cloudflare.com/turnstile/v0/api.js?render=explicit";
const FIELD = "human";
const REFUSED = 403;

export function human(form, { signal }) {
  const holder = document.querySelector("[data-human-holder]");
  if (!holder) return;

  const notice = holder.querySelector("[data-human-notice]");
  const slot = document.createElement("div");
  let widget = null;
  let token = "";
  let isStarted = false;
  let isSpent = false;
  let isUnavailable = false;
  let held = null;

  const release = () => {
    if (!held) return;
    const { submitter } = held;

    held = null;
    form.classList.remove("htmx-request");
    if (!form.isConnected) return;
    form.requestSubmit(submitter?.form === form ? submitter : undefined);
  };

  const fail = () => {
    isUnavailable = true;
    release();
  };

  const prepare = () => {
    if (isStarted) {
      if (!isSpent || widget === null) return;
      isSpent = false;
      slot.hidden = false;
      window.turnstile.reset(widget);
      return;
    }
    isStarted = true;
    isUnavailable = false;
    holder.prepend(slot);
    loadLibrary(SCRIPT, "turnstile")
      .then((turnstile) => {
        if (signal.aborted) return;
        widget = turnstile.render(slot, {
          sitekey: holder.dataset.humanHolder,
          action: form.dataset.human,
          appearance: "interaction-only",
          "response-field": false,
          callback: (value) => {
            token = value;
            isUnavailable = false;
            release();
          },
          "expired-callback": () => {
            token = "";
          },
          "error-callback": () => {
            fail();
            return true;
          },
        });
      })
      .catch(() => {
        isStarted = false;
        fail();
      });
  };

  form.addEventListener("focusin", prepare, { signal });
  form.addEventListener("pointerenter", prepare, { signal });

  form.addEventListener(
    "htmx:config:request",
    (event) => {
      const { ctx } = event.detail;
      if (ctx.sourceElement !== form || event.defaultPrevented) return;
      notice.hidden = true;
      if (token) {
        ctx.request.body.set(FIELD, token);
        token = "";
        isSpent = true;
        slot.hidden = true;
        return;
      }
      if (isUnavailable) return;
      event.preventDefault();
      held = { submitter: ctx.request.submitter };
      form.classList.add("htmx-request");
      prepare();
    },
    { signal },
  );

  form.addEventListener(
    "htmx:response:error",
    (event) => {
      const { ctx } = event.detail;
      if (ctx.sourceElement !== form || ctx.response?.status !== REFUSED) {
        return;
      }
      event.stopPropagation();
      notice.hidden = false;
      notice.focus();
    },
    { signal },
  );

  signal.addEventListener("abort", () => {
    if (widget !== null) window.turnstile.remove(widget);
    slot.remove();
  });
}
