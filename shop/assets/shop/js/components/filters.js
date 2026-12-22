import { delegate, onRequestFailure } from "../core/events.js";
import { lockPage, unlockPage } from "../core/page-lock.js";

const desktop = window.matchMedia("(min-width: 64rem)");

export function filters(root, { signal }) {
  const form = root.querySelector("form");
  const sheet = root.querySelector("[data-filters-sheet]");
  const listing = root.closest("#listing");
  let cardsBefore = 0;

  const closePopovers = (target) => {
    for (const details of root.querySelectorAll("details[open]")) {
      if (!details.contains(target)) details.open = false;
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

  form.addEventListener(
    "change",
    (event) => {
      if (event.target.name === "sort" && desktop.matches) closePopovers(null);
    },
    { signal },
  );

  listing.addEventListener(
    "htmx:after:swap",
    (event) => {
      if (event.detail.ctx.target !== listing) return;
      syncChecked();
      syncSheet();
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
      else closePopovers(null);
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
}
