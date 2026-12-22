function holder(input) {
  return input.type === "radio" ? input.closest("[data-field]") : input;
}

export function fieldMessage(input) {
  if (input.validity.valueMissing) return input.dataset.missing;
  if (!input.validity.valid) {
    return input.dataset.invalid ?? input.dataset.missing;
  }
  return "";
}

export function isMarkedInvalid(input) {
  return holder(input).getAttribute("aria-invalid") === "true";
}

export function showFieldMessage(input, message) {
  const error = input.closest("[data-field]").querySelector("[data-error]");

  error.textContent = message;
  error.hidden = message === "";
  holder(input).setAttribute("aria-invalid", message === "" ? "false" : "true");
  return message === "";
}
