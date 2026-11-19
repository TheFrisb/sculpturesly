import { lockPage, unlockPage } from "../core/page-lock.js";

const OPEN_DELAY_MILLISECONDS = 90;
const CLOSE_DELAY_MILLISECONDS = 180;
const phone = window.matchMedia("(max-width: 63.99rem)");

export function menu(header, { signal }) {
  const panel = header.querySelector("[data-menu]");
  if (!panel) return;

  const toggles = [...header.querySelectorAll("[data-menu-toggle]")];
  let timer = null;
  let opener = null;
  let pointer = "";

  const isOpen = () => header.hasAttribute("data-menu-open");

  const setOpen = (open) => {
    clearTimeout(timer);
    if (open === isOpen()) return;
    header.toggleAttribute("data-menu-open", open);
    for (const toggle of toggles) toggle.setAttribute("aria-expanded", open);
    if (open && phone.matches) lockPage(header, { inert: true, signal });
    else unlockPage(header);
  };

  const schedule = (open, delay) => {
    clearTimeout(timer);
    timer = setTimeout(() => setOpen(open), delay);
  };

  header.addEventListener(
    "pointerover",
    (event) => {
      if (event.pointerType !== "mouse") return;
      const control = event.target.closest("a, button");

      if (control?.matches("[data-menu-hover]")) {
        schedule(true, OPEN_DELAY_MILLISECONDS);
      } else if (control && !panel.contains(control)) {
        schedule(false, CLOSE_DELAY_MILLISECONDS);
      } else {
        clearTimeout(timer);
      }
    },
    { signal },
  );

  header.addEventListener(
    "pointerleave",
    (event) => {
      if (event.pointerType === "mouse") {
        schedule(false, CLOSE_DELAY_MILLISECONDS);
      }
    },
    { signal },
  );

  header.addEventListener(
    "focusout",
    (event) => {
      const next = event.relatedTarget;

      if (next && !panel.contains(next) && !toggles.includes(next)) {
        setOpen(false);
      }
    },
    { signal },
  );

  document.addEventListener(
    "pointerdown",
    (event) => {
      pointer = event.pointerType;
    },
    { capture: true, signal },
  );

  document.addEventListener(
    "click",
    (event) => {
      const toggle = event.target.closest("[data-menu-toggle]");
      const byMouse = event.detail > 0 && pointer === "mouse";

      if (!toggle) {
        if (!panel.contains(event.target)) setOpen(false);
        return;
      }
      if (byMouse && isOpen() && toggle.matches("[data-menu-hover]")) return;
      opener = toggle;
      setOpen(!isOpen());
    },
    { capture: true, signal },
  );

  document.addEventListener(
    "keydown",
    (event) => {
      if (event.key !== "Escape" || !isOpen()) return;
      const inside = panel.contains(document.activeElement);

      setOpen(false);
      if (inside) opener?.focus();
    },
    { signal },
  );

  phone.addEventListener("change", () => setOpen(false), { signal });
  signal.addEventListener("abort", () => clearTimeout(timer));
}
