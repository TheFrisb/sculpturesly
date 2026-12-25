const CONTROLS = "a[href], button, input, summary";
const SHEET = "[data-filters-sheet]";

const listAround = (element) => {
  const ids = [];
  for (let one = element; one; one = one.parentElement) {
    if (one.id && !one.matches(SHEET)) ids.push(one.id);
  }
  return ids;
};

const focusWithin = (element) => {
  const controls = element?.querySelectorAll(CONTROLS) ?? [];
  return [element, ...controls].some((control) => {
    control?.focus({ preventScroll: true });
    return control && document.activeElement === control;
  });
};

export function keepPlace() {
  document.addEventListener("htmx:before:history:update", (event) => {
    const { detail } = event;
    if (detail.response?.status >= 400) {
      event.preventDefault();
      return;
    }
    if (detail.history.type !== "push") return;
    const { activeElement: control } = document;
    const used = control.matches(":focus-visible") ? listAround(control) : [];
    const scroll = window.scrollY;
    history.replaceState({ ...history.state, scroll, used }, "");
  });
  document.addEventListener("htmx:after:swap", ({ detail: { ctx } }) => {
    const { scroll, used = [] } = history.state ?? {};
    if (ctx.target !== document.body || scroll === undefined) return;
    window.scrollTo({ top: scroll, behavior: "instant" });
    used.some((id) => focusWithin(document.getElementById(id)));
  });
}
