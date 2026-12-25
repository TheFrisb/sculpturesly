import sprite from "./icons.svg";

const SVG = "http://www.w3.org/2000/svg";
let lastId = 0;

export const isTouch = window.matchMedia("(pointer: coarse)");
export const isWide = window.matchMedia("(width >= 80rem)");
export const isNarrow = window.matchMedia("(width < 64rem)");
export const isSmall = window.matchMedia("(width < 43.75rem)");
export const isCalm = window.matchMedia("(prefers-reduced-motion: reduce)");
export const isMac = /mac|iphone|ipad/i.test(navigator.platform);
const isHandheld = Math.min(window.screen.width, window.screen.height) < 600;
const touched = isHandheld ? "phone" : "tablet";
export const device = isTouch.matches ? touched : "computer";

/** Makes an element with its attributes, listeners and children. */
export function h(tag, props, ...children) {
  const element = document.createElement(tag);

  for (const [name, value] of Object.entries(props ?? {})) {
    if (name.startsWith("on")) element.addEventListener(name.slice(2), value);
    else put(element, name, value);
  }
  element.append(...children.flat(Infinity).filter(isShown));
  return element;
}

/** Sets an attribute, or removes it for null, undefined and false. */
export function put(element, name, value) {
  if (value === null || value === undefined || value === false)
    element.removeAttribute(name);
  else {
    const text = value === true ? "" : String(value);
    if (element.getAttribute(name) !== text) element.setAttribute(name, text);
  }
}

/** Writes words into an element, and leaves the page alone when they are there. */
export function write(element, words) {
  if (element.textContent !== String(words)) element.textContent = words;
}

/** Replaces what an element holds. */
export function fill(element, ...children) {
  element.replaceChildren(...children.flat(Infinity).filter(isShown));
  return element;
}

/** Returns an id that nothing on the page has. */
export function nextId() {
  lastId += 1;
  return `w-${lastId}`;
}

/** Puts the icons into the page. */
export function addSprite() {
  const holder = h("div", { hidden: true });

  holder.innerHTML = sprite;
  document.body.prepend(holder);
}

/** Draws an icon that a screen reader leaves out. */
export function icon(name) {
  const svg = document.createElementNS(SVG, "svg");
  const use = document.createElementNS(SVG, "use");

  svg.setAttribute("class", "w-icon");
  svg.setAttribute("aria-hidden", "true");
  use.setAttribute("href", `#w-icon-${name}`);
  svg.append(use);
  return svg;
}

const unlessOff = (run) =>
  function press(event) {
    if (isOff(this))
      this.dispatchEvent(new CustomEvent("w:off", { bubbles: true }));
    else run?.call(this, event);
  };

/** Makes a button with words. */
export function button(label, run, props = {}) {
  return h(
    "button",
    {
      type: "button",
      class: "w-button",
      onclick: unlessOff(run),
      ...props,
    },
    label,
  );
}

/** Makes a button with an icon and a name. */
export function sign(name, label, run, props = {}) {
  return h(
    "button",
    {
      type: "button",
      class: "w-sign",
      "aria-label": label,
      title: label,
      onclick: unlessOff(run),
      ...props,
    },
    icon(name),
  );
}

/** Puts a label over a control, and its help and its error under it. */
export function field(label, control, { help, name, wrap = null } = {}) {
  const id = (control.id ||= nextId());
  const helpId = `${id}-help`;
  const errorId = `${id}-error`;

  const inner = control.matches("textarea") ? grow(control) : control;

  wrap?.append(inner);
  control.setAttribute(
    "aria-describedby",
    [help && helpId, errorId].filter(Boolean).join(" "),
  );
  return h(
    "div",
    { class: "w-field", "data-field": name ?? true },
    h("label", { class: "w-label", for: id }, label),
    wrap ?? inner,
    help ? h("p", { class: "w-help", id: helpId }, help) : null,
    h("p", { class: "w-error", id: errorId, hidden: true }),
  );
}

/** Says what is wrong with a field, or that nothing is. */
export function showError(control, message) {
  const error = document.getElementById(`${control.id}-error`);

  put(control, "aria-invalid", message ? "true" : null);
  if (!error) return;
  error.textContent = message;
  error.hidden = !message;
}

function grow(textarea) {
  const holder = h("span", { class: "w-grow" }, textarea);
  const mirror = () =>
    (holder.dataset.text = textarea.value || textarea.placeholder);

  textarea.rows = 1;
  textarea.addEventListener("input", mirror);
  textarea.addEventListener("w:fill", mirror);
  mirror();
  return holder;
}

/** Changes the value of a field and keeps the cursor in its place. */
export function setValue(control, value) {
  const text = value ?? "";

  if (control.value === String(text)) return;
  if (control === document.activeElement && "selectionStart" in control) {
    const end = control.value.length - (control.selectionEnd ?? 0);
    control.value = text;
    const place = Math.max(0, control.value.length - end);
    if (control.matches("textarea, [type=text], [type=search]"))
      control.setSelectionRange(place, place);
  } else control.value = text;
  control.dispatchEvent(new CustomEvent("w:fill"));
}

/** Changes what a field shows while it is empty. */
export function setHint(control, text) {
  if (control.placeholder === text) return;
  control.placeholder = text;
  control.dispatchEvent(new CustomEvent("w:fill"));
}

/** Makes a group of radio buttons. */
export function choice(label, options, { value, onchange, help } = {}) {
  const name = nextId();
  const list = h(
    "div",
    { class: "w-choices" },
    options.map((option) =>
      h(
        "label",
        { class: "w-choice" },
        h("input", {
          type: "radio",
          name,
          value: option.value,
          checked: option.value === value,
          onchange: () => onchange(option.value),
        }),
        h(
          "span",
          {},
          option.label,
          option.help ? h("small", {}, option.help) : null,
        ),
      ),
    ),
  );

  return h(
    "fieldset",
    { class: "w-field" },
    h("legend", { class: "w-label" }, label),
    list,
    help ? h("p", { class: "w-help" }, help) : null,
  );
}

/** Chooses one of a group of radio buttons. */
export function setChoice(group, value) {
  for (const input of group.querySelectorAll("input[type=radio]"))
    input.checked = input.value === String(value);
}

/** Makes a list to choose one from. */
export function select(options, { value, onchange, ...props } = {}) {
  const control = h(
    "select",
    { ...props, onchange: () => onchange(control.value) },
    options.map((option) => h("option", { value: option.value }, option.label)),
  );

  control.value = value ?? "";
  return control;
}

/** Switches a button off with a reason, and leaves it within reach. */
export function setOff(control, reason) {
  const name = control.dataset.title ?? control.getAttribute("aria-label");

  put(control, "aria-disabled", reason ? "true" : null);
  put(control, "title", reason || name || null);
}

export const isOff = (control) =>
  control.getAttribute("aria-disabled") === "true";

/** Lets the parts of the screen hear of each other. */
export function createEvents() {
  const listeners = new Map();

  return {
    on(names, listener, { signal } = {}) {
      for (const name of names.split(" "))
        listeners.set(name, [...(listeners.get(name) ?? []), listener]);
      signal?.addEventListener("abort", () => {
        for (const [name, known] of listeners)
          listeners.set(
            name,
            known.filter((one) => one !== listener),
          );
      });
    },
    emit(name, detail) {
      for (const listener of listeners.get(name) ?? []) listener(detail);
    },
  };
}

/** Runs a function once nobody has asked for it for a while. */
export function debounce(run, delay) {
  let timer = 0;
  const later = (...values) => {
    clearTimeout(timer);
    timer = setTimeout(() => run(...values), delay);
  };

  later.cancel = () => clearTimeout(timer);
  return later;
}

/** Writes a number with the word for one or for many. */
export function count(number, one, many) {
  return number === 1
    ? one
    : many.replaceAll("{n}", number.toLocaleString("en-GB"));
}

/** Scrolls an element into view. */
function reveal(element, block = "center") {
  element.scrollIntoView({
    block,
    behavior: isCalm.matches ? "instant" : "smooth",
  });
}

/** Cuts a text after a whole word. */
export function firstWords(text, limit = 40) {
  if (text.length <= limit) return text;
  const cut = text.slice(0, limit + 1);

  return `${cut.slice(0, Math.max(cut.lastIndexOf(" "), limit / 2)).trimEnd()} …`;
}

const isShown = (child) =>
  child !== null && child !== undefined && child !== false && child !== "";

/** Scrolls to an element and marks it for a moment. */
export function flash(element) {
  reveal(element);
  element.classList.add("is-shown");
  setTimeout(() => element.classList.remove("is-shown"), 1600);
}
