import {
  fieldMessage,
  isMarkedInvalid,
  showFieldMessage,
} from "../core/fields.js";

const FIELDS = "[data-field] :is(input, select, textarea)";

export function validate(form, { signal }) {
  const check = (input) =>
    showFieldMessage(
      input,
      input.matches(":disabled") ? "" : fieldMessage(input),
    );

  const fieldOf = (target) => (target.matches(FIELDS) ? target : null);

  form.addEventListener(
    "focusout",
    (event) => {
      const input = fieldOf(event.target);
      if (input) check(input);
    },
    { signal },
  );

  form.addEventListener(
    "input",
    (event) => {
      const input = fieldOf(event.target);
      if (input && isMarkedInvalid(input)) check(input);
    },
    { signal },
  );

  form.addEventListener(
    "htmx:config:request",
    (event) => {
      if (event.detail.ctx.sourceElement !== form) return;
      const invalid = [...form.querySelectorAll(FIELDS)].filter(
        (input) => !check(input),
      );

      if (invalid.length === 0) return;
      event.preventDefault();
      invalid[0].focus();
    },
    { signal },
  );
}
