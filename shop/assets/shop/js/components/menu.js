import { onCloseRequest } from "../core/close-request.js";
import { lockPage, unlockPage } from "../core/page-lock.js";

const WIDE = window.matchMedia("(min-width: 80rem)");
const REDUCED_MOTION = window.matchMedia("(prefers-reduced-motion: reduce)");
const SCROLL_AWAY_PIXELS = 48;

const isExpanded = (button) => button.getAttribute("aria-expanded") === "true";

const setExpanded = (button, expanded) =>
  button.setAttribute("aria-expanded", String(expanded));

export function menu(header, { signal }) {
  const nav = header.querySelector("[data-menu]");
  const toggle = header.querySelector("[data-menu-toggle]");
  const entries = [...nav.querySelectorAll("[data-menu-entry]")];
  let isPrepared = false;
  let openedAt = 0;
  let stopWatching = null;

  const isOpen = () => header.hasAttribute("data-menu-open");

  const openEntry = () => entries.find(isExpanded);

  const collapse = () => {
    for (const entry of entries) setExpanded(entry, false);
  };

  const close = () => {
    if (WIDE.matches) collapse();
    stopWatching?.();
    stopWatching = null;
    header.removeAttribute("data-menu-open");
    setExpanded(toggle, false);
    unlockPage(header);
  };

  const open = () => {
    header.setAttribute("data-menu-open", "");
    setExpanded(toggle, true);
    lockPage(header, { inert: true, signal });
    stopWatching = onCloseRequest(
      () => {
        close();
        toggle.focus();
      },
      { signal },
    );
    if (isPrepared) return;
    isPrepared = true;
    for (const entry of entries) {
      setExpanded(entry, "menuStandsOpen" in entry.dataset);
    }
    nav
      .querySelector(":scope > ul > li > [aria-current]")
      ?.parentElement.scrollIntoView({ block: "nearest" });
  };

  const pressEntry = (entry) => {
    const expanded = !isExpanded(entry);

    if (WIDE.matches) {
      collapse();
      header.toggleAttribute("data-menu-open", expanded);
      openedAt = window.scrollY;
    }
    setExpanded(entry, expanded);
    if (!expanded || WIDE.matches) return;
    entry.parentElement.scrollIntoView({
      behavior: REDUCED_MOTION.matches ? "auto" : "smooth",
      block: "nearest",
    });
  };

  const closeWhenLeft = ({ type, target }) => {
    if (!isOpen()) return;
    if (!WIDE.matches) {
      if (!header.contains(target) && !target.closest("dialog")) close();
      return;
    }
    const pressed = type === "pointerdown" || !target.matches(":focus-visible");

    if (pressed && target.closest("[data-menu-entry]")) return;
    if (!openEntry().parentElement.contains(target)) close();
  };

  const closeWhenScrolled = () => {
    if (!WIDE.matches || !isOpen()) return;
    if (Math.abs(window.scrollY - openedAt) < SCROLL_AWAY_PIXELS) return;
    const entry = openEntry();
    const heldFocus = entry.parentElement.contains(document.activeElement);

    close();
    if (heldFocus) entry.focus({ preventScroll: true });
  };

  const closeOnEscape = ({ key, target }) => {
    if (key !== "Escape" || !WIDE.matches || !isOpen()) return;
    if (target.closest("dialog")) return;
    const entry = openEntry();

    close();
    entry.focus();
  };

  toggle.addEventListener("click", () => (isOpen() ? close() : open()), {
    signal,
  });
  for (const entry of entries) {
    entry.addEventListener("click", () => pressEntry(entry), { signal });
  }
  document.addEventListener("pointerdown", closeWhenLeft, { signal });
  document.addEventListener("focusin", closeWhenLeft, { signal });
  document.addEventListener("keydown", closeOnEscape, { signal });
  window.addEventListener("scroll", closeWhenScrolled, {
    passive: true,
    signal,
  });
  window.addEventListener("pagehide", close, { signal });
  WIDE.addEventListener(
    "change",
    () => {
      close();
      collapse();
      isPrepared = false;
    },
    { signal },
  );
}
