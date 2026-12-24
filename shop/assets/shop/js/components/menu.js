import { onCloseRequest } from "../core/close-request.js";
import { lockPage, unlockPage } from "../core/page-lock.js";

const WIDE = window.matchMedia("(min-width: 80rem)");
const OPEN_DELAY = 280;
const SWITCH_DELAY = 130;
const LEAVE_DELAY = 350;
const HELD_OPEN = 600;
const LEVEL_REST = 400;
const SCROLL_AWAY_PIXELS = 48;

const isExpanded = (button) => button.getAttribute("aria-expanded") === "true";

const setExpanded = (button, expanded) =>
  button.setAttribute("aria-expanded", String(expanded));

const panelOf = (entry) =>
  document.getElementById(entry.getAttribute("aria-controls"));

export function menu(header, { signal }) {
  const nav = header.querySelector("[data-menu]");
  const toggle = header.querySelector("[data-menu-toggle]");
  const mark = nav.querySelector("[data-menu-mark]");
  const entries = [...nav.querySelectorAll("[data-menu-entry]")];
  const links = [...nav.querySelectorAll("[data-menu-link]")];
  let openedAt = 0;
  let leftAt = -Infinity;
  let scrolledAt = 0;
  let timer = 0;
  let stopWatching = null;

  const isOpen = () => header.hasAttribute("data-menu-open");

  const openEntry = () => entries.find(isExpanded);

  const later = (run, delay) => {
    clearTimeout(timer);
    timer = setTimeout(run, delay);
  };

  const watch = (handler) => {
    stopWatching?.();
    stopWatching = handler && onCloseRequest(handler, { signal });
  };

  const collapse = () => {
    for (const entry of entries) setExpanded(entry, false);
  };

  const close = () => {
    clearTimeout(timer);
    watch(null);
    if (WIDE.matches && openEntry()) {
      panelOf(openEntry()).style.setProperty("--menu-from", 0);
      collapse();
    }
    nav.style.setProperty("--menu-height", "0px");
    header.removeAttribute("data-menu-open");
    setExpanded(toggle, false);
    unlockPage(header);
  };

  const closeSheet = () => {
    close();
    toggle.focus();
  };

  const openSheet = () => {
    collapse();
    header.setAttribute("data-menu-used", "");
    header.setAttribute("data-menu-open", "");
    setExpanded(toggle, true);
    lockPage(header, { inert: true, signal });
    watch(closeSheet);
  };

  const leaveLevel = () => {
    const entry = openEntry();
    if (!entry) return;

    leftAt = performance.now();
    setExpanded(entry, false);
    entry.focus({ preventScroll: true });
    watch(closeSheet);
  };

  const openLevel = (entry) => {
    const panel = panelOf(entry);

    collapse();
    setExpanded(entry, true);
    panel.scrollTop = 0;
    panel
      .querySelector("[data-menu-back]")
      .focus({ preventScroll: true, focusVisible: false });
    watch(leaveLevel);
  };

  const fitSheet = () => {
    const { offsetHeight } = panelOf(openEntry());
    nav.style.setProperty("--menu-height", `${offsetHeight}px`);
  };

  const moveMark = (entry) => {
    const { paddingLeft } = getComputedStyle(entry);
    const inset = parseFloat(paddingLeft);
    const box = entry.getBoundingClientRect();
    const start = box.left + inset - nav.getBoundingClientRect().left;

    mark.style.translate = `${start}px`;
    mark.style.scale = `${box.width - 2 * inset} 1`;
  };

  const openPanel = (entry) => {
    const before = openEntry();
    if (before === entry) return;
    const step = before
      ? Math.sign(entries.indexOf(entry) - entries.indexOf(before))
      : 0;

    if (before) {
      panelOf(before).style.setProperty("--menu-from", -step);
      setExpanded(before, false);
    } else {
      scrolledAt = window.scrollY;
    }
    openedAt = performance.now();
    header.setAttribute("data-menu-used", "");
    panelOf(entry).style.setProperty("--menu-from", step);
    moveMark(entry);
    setExpanded(entry, true);
    panelOf(entry).scrollTop = 0;
    fitSheet();
    header.setAttribute("data-menu-open", "");
  };

  const pressEntry = (entry) => {
    if (!WIDE.matches) {
      if (performance.now() - leftAt > LEVEL_REST) openLevel(entry);
      return;
    }
    clearTimeout(timer);
    if (isExpanded(entry) && performance.now() - openedAt > HELD_OPEN) close();
    else openPanel(entry);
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

  const closeWhenPointerLeft = () => {
    if (!isOpen()) return;
    if (openEntry().parentElement.querySelector(":focus-visible")) return;
    close();
  };

  const closeWhenScrolled = () => {
    if (!WIDE.matches || !isOpen()) return;
    if (Math.abs(window.scrollY - scrolledAt) < SCROLL_AWAY_PIXELS) return;
    const entry = openEntry();
    const heldFocus = entry.parentElement.contains(document.activeElement);

    close();
    if (heldFocus) entry.focus({ preventScroll: true });
  };

  const steer = (event) => {
    if (!WIDE.matches || !isOpen() || event.target.closest("dialog")) return;
    const entry = openEntry();

    if (event.key === "Escape") {
      close();
      entry.focus();
    } else if (event.key === "ArrowDown" && event.target === entry) {
      event.preventDefault();
      panelOf(entry).querySelector("a").focus();
    }
  };

  const onHover = (element, run) => {
    element.addEventListener(
      "pointerenter",
      ({ pointerType }) => {
        if (pointerType !== "mouse" || !WIDE.matches) return;
        later(run, isOpen() ? SWITCH_DELAY : OPEN_DELAY);
      },
      { signal },
    );
    element.addEventListener("pointerleave", () => clearTimeout(timer), {
      signal,
    });
  };

  toggle.addEventListener(
    "click",
    () => (isOpen() ? closeSheet() : openSheet()),
    { signal },
  );
  for (const entry of entries) {
    entry.addEventListener("click", () => pressEntry(entry), { signal });
    onHover(entry, () => openPanel(entry));
    panelOf(entry)
      .querySelector("[data-menu-back]")
      .addEventListener("click", leaveLevel, { signal });
  }
  for (const link of links) onHover(link, close);
  header.addEventListener("pointerenter", () => clearTimeout(timer), {
    signal,
  });
  header.addEventListener(
    "pointerleave",
    ({ pointerType }) => {
      if (pointerType !== "mouse" || !WIDE.matches) return;
      later(closeWhenPointerLeft, LEAVE_DELAY);
    },
    { signal },
  );
  document.addEventListener("pointerdown", closeWhenLeft, { signal });
  document.addEventListener("focusin", closeWhenLeft, { signal });
  document.addEventListener("keydown", steer, { signal });
  window.addEventListener("scroll", closeWhenScrolled, {
    passive: true,
    signal,
  });
  window.addEventListener(
    "resize",
    () => {
      if (!WIDE.matches || !isOpen()) return;
      fitSheet();
      moveMark(openEntry());
    },
    { signal },
  );
  window.addEventListener("pagehide", close, { signal });
  WIDE.addEventListener(
    "change",
    () => {
      close();
      collapse();
    },
    { signal },
  );
}
