import { delegate, onRequestFailure } from "../core/events.js";
import { lockPage, unlockPage } from "../core/page-lock.js";

const desktop = window.matchMedia("(min-width: 64rem)");
const REDUCED_MOTION = window.matchMedia("(prefers-reduced-motion: reduce)");
const DOUBLE_CLICK_MS = 500;

export function filters(root, { signal }) {
  const form = root.querySelector("form");
  const sheet = root.querySelector("[data-filters-sheet]");
  const listing = root.closest("#listing");
  let cardsBefore = 0;
  let openedAt = -DOUBLE_CLICK_MS;

  const syncMore = () => {
    const more = root.querySelector("[data-filters-more]");
    if (more && !desktop.matches) more.open = true;
  };

  const closePopovers = (target) => {
    for (const details of root.querySelectorAll("details[open]")) {
      if (!details.contains(target)) details.open = false;
    }
    syncMore();
  };

  const dismissPopover = () => {
    const focused = [...root.querySelectorAll("details[open]")].find(
      (details) => details.contains(document.activeElement),
    );
    closePopovers(null);
    focused?.firstElementChild.focus();
  };

  const showOpened = ({ target: details, timeStamp }) => {
    if (!details.open) return;
    openedAt = timeStamp;
    const [heading, panel] = details.children;
    if (desktop.matches && !details.parentElement.closest("details")) {
      panel.scrollIntoView({
        behavior: REDUCED_MOTION.matches ? "auto" : "smooth",
        block: "nearest",
      });
    } else if (details.hasAttribute("name")) {
      panel.scrollIntoView({ block: "nearest" });
      heading.scrollIntoView({ block: "nearest" });
    }
  };

  const syncSheet = () => {
    const isModal = !desktop.matches;
    sheet.setAttribute("role", isModal ? "dialog" : "group");
    if (isModal) sheet.setAttribute("aria-modal", "true");
    else sheet.removeAttribute("aria-modal");
    if (isModal && root.hasAttribute("data-open")) {
      lockPage(sheet, { inert: true, signal });
    } else {
      unlockPage(sheet);
    }
  };

  const setSheetOpen = (open) => {
    if (open === root.hasAttribute("data-open")) return;
    root.toggleAttribute("data-open", open);
    syncSheet();
    root
      .querySelector(open ? "[data-filters-close]" : "[data-filters-open]")
      .focus();
  };

  const syncChecked = () => {
    for (const input of form.elements) {
      if ("defaultChecked" in input) input.checked = input.defaultChecked;
    }
  };

  const showResults = () => {
    const results = listing.querySelector("#results");
    const offset =
      results.getBoundingClientRect().top - root.getBoundingClientRect().bottom;

    if (offset < 0) window.scrollBy({ top: offset });
  };

  delegate(root, "click", "[data-filters-open]", () => setSheetOpen(true), {
    signal,
  });
  delegate(root, "click", "[data-filters-close]", () => setSheetOpen(false), {
    signal,
  });

  root.addEventListener("toggle", showOpened, { capture: true, signal });

  form.addEventListener(
    "click",
    (event) => {
      const choice = event.target.closest("label")?.control;
      if (!choice || !event.detail) return;
      if (event.timeStamp - openedAt < DOUBLE_CLICK_MS) event.preventDefault();
      else if (choice.name === "sort" && desktop.matches) dismissPopover();
    },
    { signal },
  );

  listing.addEventListener(
    "htmx:after:swap",
    (event) => {
      if (event.detail.ctx.target !== listing) return;
      syncChecked();
      syncSheet();
      syncMore();
      showResults();
    },
    { signal },
  );

  onRequestFailure(
    listing,
    (event) => {
      if (event.detail.ctx?.target === listing) syncChecked();
    },
    { signal },
  );

  document.addEventListener(
    "htmx:before:swap",
    (event) => {
      if (event.detail.ctx.target?.id !== "grid") return;
      cardsBefore = event.detail.ctx.target.children.length;
    },
    { signal },
  );

  document.addEventListener(
    "htmx:after:swap",
    (event) => {
      if (event.detail.ctx.target?.id !== "grid") return;
      event.detail.ctx.target.children[cardsBefore]
        ?.querySelector("a")
        ?.focus();
    },
    { signal },
  );

  document.addEventListener(
    "click",
    (event) => {
      if (desktop.matches) closePopovers(event.target);
    },
    { signal },
  );

  document.addEventListener(
    "keydown",
    (event) => {
      if (event.key !== "Escape") return;
      if (root.hasAttribute("data-open")) setSheetOpen(false);
      else dismissPopover();
    },
    { signal },
  );

  desktop.addEventListener(
    "change",
    () => {
      setSheetOpen(false);
      syncSheet();
      closePopovers(null);
    },
    { signal },
  );

  syncSheet();
  syncMore();
}
