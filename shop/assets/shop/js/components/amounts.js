import { delegate } from "../core/events.js";

const PAUSE = 600;
const DOUBT = 900;
const THOUSANDS = /(\d)[\s.,](?=\d{3}(?!\d))/g;
const AMOUNT = /\d+(?:[.,]\d+)?/g;
const FIELDS = "[data-filters-typed]";

function readAmounts(text) {
  const amounts = text.replace(THOUSANDS, "$1").match(AMOUNT) ?? [];
  return amounts.map((amount) => parseFloat(amount.replace(",", ".")));
}

export function readRange(fields, attribute = "value") {
  const [low, high] = [...fields.querySelectorAll("input")].map((input) =>
    readAmounts(input[attribute]),
  );
  const both = [low, high].find((amounts) => amounts.length > 1);
  const [lowest = 0, highest = 0] = both ?? [low[0], high[0]];
  return [lowest, highest];
}

export function watchAmounts(root, send, { signal }) {
  let field = null;
  let timer = 0;
  let isDown = false;
  let isWaiting = false;

  const forget = () => {
    clearTimeout(timer);
    field = null;
  };

  const tidyFields = () => {
    const fields = field?.isConnected && field.closest(FIELDS);
    if (!fields) return null;
    const inputs = [...fields.querySelectorAll("input")];
    const other = inputs.find((input) => input !== field);
    const amounts = readAmounts(other.value);
    if (readAmounts(field.value).length > 1) other.value = "";
    else if (amounts.length > 1) other.value = amounts[inputs.indexOf(other)];
    return fields;
  };

  const settle = () => {
    const fields = tidyFields();
    forget();
    return Boolean(fields) && send(fields);
  };

  const rest = ({ isSure = false } = {}) => {
    const fields = tidyFields();
    if (!fields) return;
    const [low, high] = readRange(fields);
    if (high && low > high) return;
    const { lowest, highest } = fields.dataset;
    const isDoubtful = (high && high < lowest) || low > highest;
    if (isDoubtful && !isSure) {
      timer = setTimeout(() => rest({ isSure: true }), DOUBT);
    } else send(fields);
  };

  delegate(
    root,
    "input",
    `${FIELDS} input`,
    (_event, input) => {
      forget();
      field = input;
      timer = setTimeout(rest, PAUSE);
    },
    { signal },
  );

  delegate(
    root,
    "focusout",
    FIELDS,
    ({ relatedTarget }, fields) => {
      if (!field || fields.contains(relatedTarget)) return;
      if (isDown) isWaiting = true;
      else setTimeout(settle);
    },
    { signal },
  );

  document.addEventListener("pointerdown", () => (isDown = true), {
    capture: true,
    signal,
  });
  for (const type of ["pointerup", "pointercancel"]) {
    document.addEventListener(
      type,
      () => {
        isDown = false;
        if (isWaiting) setTimeout(settle);
        isWaiting = false;
      },
      { capture: true, signal },
    );
  }

  const isPending = (input) =>
    field !== null && field.closest(FIELDS) === input.closest(FIELDS);

  return { forget, settle, isPending };
}
