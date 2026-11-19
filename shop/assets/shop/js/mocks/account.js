import { fieldMessage, showFieldMessage } from "../core/fields.js";

const RESPONSE_MILLISECONDS = 900;
const SAVED_MILLISECONDS = 4000;
const FIELDS = "[data-field] :is(input, select, textarea)";

export function account(root, { signal }) {
  const entry = root.querySelector("[data-account-entry]");
  const done = root.querySelector("[data-account-done]");
  const notice = root.querySelector("[data-account-notice]");
  const resend = root.querySelector("[data-account-resend]");

  const validate = (input) => showFieldMessage(input, fieldMessage(input));
  const fieldOf = (target) => (target.matches(FIELDS) ? target : null);

  const respond = (form) => {
    const saved = form.querySelector("[data-account-saved]");

    if (form.dataset.next) {
      window.location.assign(form.dataset.next);
    } else if (saved) {
      if ("clear" in form.dataset) form.reset();
      saved.hidden = false;
      setTimeout(() => {
        saved.hidden = true;
      }, SAVED_MILLISECONDS);
    } else if (done) {
      for (const element of done.querySelectorAll("[data-account-email]")) {
        element.textContent = form.elements.email.value.trim();
      }
      entry.hidden = true;
      done.hidden = false;
      done.focus();
    } else if (notice) {
      notice.hidden = false;
      notice.focus();
    }
  };

  for (const form of root.querySelectorAll("form")) {
    const submit = form.querySelector("button:not([type=button])");
    if (!submit) continue;
    const label = submit.querySelector("[data-submit-label]") ?? submit;
    const submitLabel = label.textContent;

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
      "submit",
      (event) => {
        event.preventDefault();
        const invalid = [...form.querySelectorAll(FIELDS)].filter(
          (input) => !validate(input),
        );

        if (invalid.length > 0) {
          invalid[0].focus();
          return;
        }
        if (notice) notice.hidden = true;
        submit.disabled = true;
        label.textContent = "One moment…";
        setTimeout(() => {
          submit.disabled = false;
          label.textContent = submitLabel;
          respond(form);
        }, RESPONSE_MILLISECONDS);
      },
      { signal },
    );
  }

  resend?.addEventListener(
    "click",
    () => {
      resend.disabled = true;
      resend.textContent = "Sent. Check your inbox";
    },
    { signal },
  );
}
