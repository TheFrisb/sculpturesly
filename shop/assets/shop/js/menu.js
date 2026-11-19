const header = document.querySelector("[data-header]");
const menu = header?.querySelector("[data-menu]");

if (menu) {
  const OPEN_DELAY_MILLISECONDS = 90;
  const CLOSE_DELAY_MILLISECONDS = 180;
  const toggles = [...header.querySelectorAll("[data-menu-toggle]")];
  const phone = window.matchMedia("(max-width: 63.99rem)");
  let timer = null;
  let opener = null;
  let locked = false;
  let pointer = "";

  const isOpen = () => header.hasAttribute("data-menu-open");

  const lock = (next) => {
    if (next === locked) return;
    locked = next;
    document.documentElement.classList.toggle("overflow-hidden", locked);
    [...document.body.children].forEach((element) => {
      if (element !== header) element.inert = locked;
    });
  };

  const setOpen = (open) => {
    clearTimeout(timer);
    if (open === isOpen()) return;
    header.toggleAttribute("data-menu-open", open);
    toggles.forEach((toggle) => toggle.setAttribute("aria-expanded", open));
    lock(open && phone.matches);
  };

  const schedule = (open, delay) => {
    clearTimeout(timer);
    timer = setTimeout(() => setOpen(open), delay);
  };

  header.addEventListener("pointerover", (event) => {
    if (event.pointerType !== "mouse") return;
    const control = event.target.closest("a, button");

    if (control?.matches("[data-menu-hover]")) {
      schedule(true, OPEN_DELAY_MILLISECONDS);
    } else if (control && !menu.contains(control)) {
      schedule(false, CLOSE_DELAY_MILLISECONDS);
    } else {
      clearTimeout(timer);
    }
  });

  header.addEventListener("pointerleave", (event) => {
    if (event.pointerType === "mouse") {
      schedule(false, CLOSE_DELAY_MILLISECONDS);
    }
  });

  header.addEventListener("focusout", (event) => {
    const next = event.relatedTarget;

    if (next && !menu.contains(next) && !toggles.includes(next)) {
      setOpen(false);
    }
  });

  document.addEventListener(
    "pointerdown",
    (event) => {
      pointer = event.pointerType;
    },
    true,
  );

  document.addEventListener(
    "click",
    (event) => {
      const toggle = event.target.closest("[data-menu-toggle]");
      const byMouse = event.detail > 0 && pointer === "mouse";

      if (!toggle) {
        if (!menu.contains(event.target)) setOpen(false);
        return;
      }
      if (byMouse && isOpen() && toggle.matches("[data-menu-hover]")) return;
      opener = toggle;
      setOpen(!isOpen());
    },
    true,
  );

  document.addEventListener("keydown", (event) => {
    if (event.key !== "Escape" || !isOpen()) return;
    const inside = menu.contains(document.activeElement);

    setOpen(false);
    if (inside) opener?.focus();
  });

  phone.addEventListener("change", () => setOpen(false));
}
