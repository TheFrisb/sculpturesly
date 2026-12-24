import { delegate } from "../core/events.js";

const WIDE = window.matchMedia("(min-width: 64rem)");

export function picker(root, { signal }) {
  const last = {};
  let pressed = {};

  const find = (selector) => root.querySelector(selector);
  const tabs = () => [...root.querySelectorAll('[name="by"]')];
  const list = () => {
    const by = tabs().find((tab) => tab.checked)?.value;
    return find(by ? `[data-picker-list="${by}"]` : "[data-picker-list]");
  };

  const sync = () => {
    for (const tab of tabs()) tab.checked = tab.defaultChecked;
    const open = find("[data-stands-open]");
    if (WIDE.matches) open?.setAttribute("aria-current", "true");
    else open?.removeAttribute("aria-current");
    const picked = find("[data-pick][aria-current]");
    if (!picked) return;
    last[picked.closest("[data-picker-list]").dataset.pickerList] =
      picked.dataset.pick;
  };

  const unfold = () => find("#picker").removeAttribute("data-folded");
  const scrollTo = (element) => element.scrollIntoView({ behavior: "instant" });

  root.addEventListener(
    "change",
    ({ target }) => {
      if (!WIDE.matches) {
        unfold();
        return;
      }
      const tiles = [...list().querySelectorAll("[data-pick]")];
      const tile = tiles.find((one) => one.dataset.pick === last[target.value]);
      (tile ?? tiles[0]).click();
    },
    { signal },
  );

  delegate(
    root,
    "click",
    "[data-picker-change]",
    () => {
      unfold();
      scrollTo(find("[data-picker-tabs]") ?? list());
      list().querySelector("[aria-current]")?.focus({ preventScroll: true });
    },
    { signal },
  );

  root.addEventListener(
    "htmx:before:swap",
    ({ detail: { ctx } }) => {
      pressed = {
        isPick: ctx.sourceElement.matches("[data-pick]"),
        isWider: ctx.sourceElement.matches("[data-picker-widen]"),
      };
    },
    { signal },
  );

  root.addEventListener(
    "htmx:after:swap",
    () => {
      sync();
      const { isPick, isWider } = pressed;
      if (!WIDE.matches && (isPick || isWider)) {
        scrollTo(find("[data-picker-picked]"));
      }
      if (!WIDE.matches && isPick) {
        find("#picked").focus({ preventScroll: true });
      } else if (isWider || !root.contains(document.activeElement)) {
        find("[data-picker-limits] [aria-current]").focus({
          preventScroll: true,
        });
      }
    },
    { signal },
  );

  WIDE.addEventListener("change", sync, { signal });

  sync();
}
