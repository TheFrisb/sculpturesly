const account = document.querySelector("[data-account]");

if (account) {
  const RESPONSE_MILLISECONDS = 900;
  const SAVED_MILLISECONDS = 4000;
  const FIELDS = "[data-field] :is(input, select, textarea)";
  const entry = account.querySelector("[data-account-entry]");
  const done = account.querySelector("[data-account-done]");
  const notice = account.querySelector("[data-account-notice]");
  const resend = account.querySelector("[data-account-resend]");

  const messageFor = (input) => {
    if (input.validity.valueMissing) return input.dataset.missing;
    if (!input.validity.valid) {
      return input.dataset.invalid ?? input.dataset.missing;
    }
    return "";
  };

  const validate = (input) => {
    const error = input.closest("[data-field]").querySelector("[data-error]");
    const message = messageFor(input);

    error.textContent = message;
    error.hidden = message === "";
    input.setAttribute("aria-invalid", message === "" ? "false" : "true");
    return message === "";
  };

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
      done.querySelectorAll("[data-account-email]").forEach((element) => {
        element.textContent = form.elements.email.value.trim();
      });
      entry.hidden = true;
      done.hidden = false;
      done.focus();
    } else {
      notice.hidden = false;
      notice.focus();
    }
  };

  account.querySelectorAll("form").forEach((form) => {
    const submit = form.querySelector("button:not([type=button])");
    const label = submit.querySelector("[data-submit-label]") ?? submit;
    const submitLabel = label.textContent;

    form.addEventListener("focusout", (event) => {
      const input = fieldOf(event.target);
      if (input) validate(input);
    });

    form.addEventListener("input", (event) => {
      const input = fieldOf(event.target);
      if (input?.getAttribute("aria-invalid") === "true") validate(input);
    });

    form.addEventListener("submit", (event) => {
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
    });
  });

  resend?.addEventListener("click", () => {
    resend.disabled = true;
    resend.textContent = "Sent. Check your inbox";
  });
}
