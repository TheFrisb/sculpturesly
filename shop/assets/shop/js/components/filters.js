import { delegate } from "../core/events.js";
import { lockPage, unlockPage } from "../core/page-lock.js";

const desktop = window.matchMedia("(min-width: 64rem)");

export function filters(root, { signal }) {
  const form = root.querySelector("form");
  const listing = root.closest("#listing");

  const closePopovers = (target) => {
    for (const details of root.querySelectorAll("details[open]")) {
      if (!details.contains(target)) details.open = false;
    }
  };

  const setSheetOpen = (open) => {
    if (open === root.hasAttribute("data-open")) return;
    root.toggleAttribute("data-open", open);
    if (open) lockPage(root, { signal });
    else unlockPage(root);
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
      showResults();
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
      closePopovers(null);
    },
    { signal },
  );
}
