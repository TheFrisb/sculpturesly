export const money = (amount) =>
  `${amount.toLocaleString("en", { minimumFractionDigits: 2, maximumFractionDigits: 2 })} EUR`;

export function readStorage(storage, key, fallback) {
  try {
    return JSON.parse(storage.getItem(key)) ?? fallback;
  } catch {
    return fallback;
  }
}

export function writeStorage(storage, key, value) {
  try {
    storage.setItem(key, JSON.stringify(value));
  } catch {
    return;
  }
}

export function fieldMessage(input) {
  if (input.validity.valueMissing) return input.dataset.missing;
  if (!input.validity.valid) {
    return input.dataset.invalid ?? input.dataset.missing;
  }
  return "";
}

export function showFieldMessage(input, message) {
  const error = input.closest("[data-field]").querySelector("[data-error]");

  error.textContent = message;
  error.hidden = message === "";
  input.setAttribute("aria-invalid", message === "" ? "false" : "true");
  return message === "";
}
