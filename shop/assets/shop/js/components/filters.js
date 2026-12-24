import { onCloseRequest } from "../core/close-request.js";
import { delegate, onRequestFailure } from "../core/events.js";
import { lockPage, unlockPage } from "../core/page-lock.js";

const WIDE = window.matchMedia("(min-width: 64rem)");
const REDUCED_MOTION = window.matchMedia("(prefers-reduced-motion: reduce)");

export function filters(root, { signal }) {
  const bar = root.querySelector("#filter-bar");
  if (!bar) return;
  const form = bar.querySelector("form");
  const sheet = bar.querySelector("#filter-sheet");
  const dialog = bar.querySelector("[data-filters-dialog]");
  const scroller = bar.querySelector("[data-filters-scroll]");
  let opener = bar.querySelector("[data-filters-open]");
  let chosen = null;
  let before = null;
  let stopWatching = null;

  const isSheetOpen = () => root.dataset.open === "true";
  const groups = () => [...bar.querySelectorAll("[data-filter-group]")];
  const top = (element) => element.getBoundingClientRect().top;
  const bottom = (element) => element.getBoundingClientRect().bottom;

  const syncInputs = () => {
    for (const input of form.querySelectorAll("input")) {
      input.checked = input.defaultChecked;
      input.indeterminate = "partial" in input.dataset;
    }
  };

  const syncState = () => {
    const isOpen = isSheetOpen();
    dialog.setAttribute("role", isOpen ? "dialog" : "group");
    if (isOpen) {
      dialog.setAttribute("aria-modal", "true");
      lockPage(sheet, { inert: true, signal });
    } else {
      dialog.removeAttribute("aria-modal");
      unlockPage(sheet);
    }
    root
      .querySelector("[data-filters-more-links]")
      ?.setAttribute("aria-expanded", "linksOpen" in root.dataset);
  };

  const closeGroups = (kept = null) => {
    for (const group of groups()) {
      if (!group.contains(kept)) group.open = false;
    }
  };

  const dismissGroup = () => {
    const group = groups().find((one) => one.open);
    if (!group) return;
    const hadFocus = group.contains(document.activeElement);
    group.open = false;
    if (hadFocus) group.firstElementChild.focus();
  };

  const openSheet = (button) => {
    const asked = document.getElementById(button.dataset.filtersOpen);
    opener = button;
    for (const group of groups()) group.open = group === asked;
    root.dataset.open = "true";
    syncState();
    stopWatching ??= onCloseRequest(() => closeSheet(), { signal });
    (
      asked?.firstElementChild ?? dialog.querySelector("[data-filters-close]")
    ).focus();
  };

  const closeSheet = async (next = opener) => {
    if (!isSheetOpen()) return;
    root.dataset.open = "closing";
    stopWatching();
    stopWatching = null;
    syncState();
    await Promise.allSettled(
      dialog.getAnimations().map((animation) => animation.finished),
    );
    if (root.dataset.open !== "closing") return;
    delete root.dataset.open;
    closeGroups();
    next.focus({ preventScroll: true });
  };

  const showResults = () => {
    const header = document.querySelector("[data-header]");
    const distance =
      top(root.querySelector("#results")) -
      Math.max(bottom(header), bottom(bar));
    if (distance < 0) window.scrollBy({ top: distance, behavior: "instant" });
  };

  const focusCount = () => {
    root.querySelector("#count").focus({ preventScroll: true });
  };

  const holdBar = (place) => {
    root.style.removeProperty("padding-top");
    window.scrollBy({ top: top(bar) - place, behavior: "instant" });
    const rest = place - top(bar);
    if (rest > 0) root.style.paddingTop = `${rest}px`;
  };

  const releaseBar = () => {
    const held = parseFloat(root.style.paddingTop);
    if (!held || groups().some((group) => group.open)) return;
    const place = top(bar);
    root.style.removeProperty("padding-top");
    const moved = place - top(bar);
    if (!moved) window.scrollBy({ top: -held, behavior: "instant" });
    else if (!REDUCED_MOTION.matches) {
      root.animate(
        { translate: [`0 ${moved}px`, "0 0"] },
        { duration: 300, easing: "ease-out" },
      );
    }
  };

  const holdRow = ({ row, place, heights }) => {
    for (const [panel, height] of heights) {
      panel.style.minHeight = `${height}px`;
    }
    if (row?.isConnected) scroller.scrollTop += top(row) - place;
  };

  const syncTheme = ({ target }) => {
    chosen = target;
    const theme = target.closest("[data-filter-theme]");
    if (!theme) return;
    const [whole, ...kinds] = theme.querySelectorAll("input");
    if (target === whole) {
      for (const kind of kinds) kind.checked = whole.checked;
    } else if (!target.checked) {
      whole.checked = false;
    }
    whole.indeterminate = !whole.checked && kinds.some((kind) => kind.checked);
  };

  delegate(
    root,
    "click",
    "[data-filters-open]",
    (_event, button) => openSheet(button),
    { signal },
  );
  delegate(root, "click", "[data-filters-close]", () => closeSheet(), {
    signal,
  });
  delegate(
    root,
    "click",
    "[data-filters-show]",
    () => closeSheet(root.querySelector("#count")),
    { signal },
  );
  delegate(
    root,
    "click",
    "[data-filters-more-links]",
    () => {
      root.toggleAttribute("data-links-open");
      syncState();
    },
    { signal },
  );

  root.addEventListener(
    "toggle",
    ({ target: details }) => {
      const isGroup = details.matches("[data-filter-group]");
      const isPopover = isGroup && !root.dataset.open;
      if (!details.open) {
        if (isGroup)
          details.lastElementChild.style.removeProperty("min-height");
        if (isPopover) releaseBar();
        return;
      }
      (isPopover ? details.lastElementChild : details).scrollIntoView({
        block: "nearest",
        behavior: REDUCED_MOTION.matches ? "instant" : "smooth",
      });
    },
    { capture: true, signal },
  );

  form.addEventListener("change", syncTheme, { capture: true, signal });

  form.addEventListener(
    "click",
    (event) => {
      const choice = event.target.closest("label")?.control;
      if (event.detail && choice?.type === "radio" && !root.dataset.open) {
        setTimeout(dismissGroup);
      }
    },
    { signal },
  );

  root.addEventListener(
    "htmx:before:swap",
    ({ detail: { ctx } }) => {
      const row = chosen?.closest("label");
      before = {
        source: ctx.sourceElement,
        isToResults: Boolean(ctx.sourceElement.closest("[data-to-results]")),
        hadFocus: root.contains(document.activeElement),
        cards: root.querySelector("#grid")?.children.length,
        bar: top(bar),
        group: chosen?.closest("[data-filter-group]"),
        row,
        place: row && top(row),
        heights: groups()
          .filter((group) => group.open)
          .map((group) => [
            group.lastElementChild,
            group.lastElementChild.offsetHeight,
          ]),
      };
    },
    { signal },
  );

  root.addEventListener(
    "htmx:after:swap",
    ({ detail: { ctx } }) => {
      if (ctx.target !== root) {
        ctx.target.children[before.cards]
          ?.querySelector("a")
          ?.focus({ preventScroll: true });
        return;
      }
      syncInputs();
      syncState();
      if (isSheetOpen()) holdRow(before);
      else if (before.source === form) {
        holdBar(before.bar);
        releaseBar();
      }
      showResults();
      const isLost = before.hadFocus && !root.contains(document.activeElement);
      if (before.isToResults || (isLost && before.source !== form)) {
        focusCount();
      } else if (isLost) before.group?.firstElementChild.focus();
    },
    { signal },
  );

  onRequestFailure(root, syncInputs, { signal });

  for (const type of ["click", "focusin"]) {
    document.addEventListener(
      type,
      ({ target }) => {
        if (type === "focusin" && !target.matches(":focus-visible")) return;
        if (!root.dataset.open) closeGroups(target);
      },
      { signal },
    );
  }

  document.addEventListener(
    "keydown",
    ({ key }) => {
      if (key === "Escape" && !root.dataset.open) dismissGroup();
    },
    { signal },
  );

  WIDE.addEventListener(
    "change",
    () => {
      closeSheet();
      closeGroups();
    },
    { signal },
  );

  syncInputs();
  syncState();
}
