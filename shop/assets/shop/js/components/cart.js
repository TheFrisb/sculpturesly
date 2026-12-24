import { onRequestFailure } from "../core/events.js";
import { lockPage, unlockPage } from "../core/page-lock.js";

const ANNOUNCE_DELAY = 300;

export function cart(root, { signal }) {
  const region = root.querySelector("[data-cart-region]");
  const closeButton = root.querySelector("button[data-cart-close]");
  let opener = null;

  const isOpen = () => root.hasAttribute("data-open");

  const clearNotices = () => {
    for (const notice of root.querySelectorAll(
      "[data-cart-notice], [data-cart-error]",
    )) {
      notice.replaceChildren();
      notice.removeAttribute("data-shown");
    }
  };

  const announce = () => {
    const notice = root.querySelector("[data-cart-notice][data-shown]");

    notice?.replaceChildren(...notice.childNodes);
  };

  const setOpen = (open) => {
    if (open === isOpen()) return;
    root.toggleAttribute("data-open", open);
    if (open) {
      opener = document.activeElement;
      lockPage(root, { inert: true, signal });
      closeButton.focus();
    } else {
      unlockPage(root);
      clearNotices();
      if (!opener?.isConnected || opener === document.body) {
        opener = document.querySelector("[data-cart-open]");
      }
      opener?.focus();
    }
  };

  const isCartRequest = (event) => event.detail.ctx?.target === region;

  const showFailure = (event) => {
    if (!isCartRequest(event)) return;
    if (event.detail.ctx.sourceElement === root) return;
    const error = root.querySelector("[data-cart-error]");

    event.stopPropagation();
    error.textContent = error.dataset.failure;
    error.toggleAttribute("data-shown", true);
    setOpen(true);
  };

  const keepFocus = (event) => {
    if (!isCartRequest(event) || !isOpen()) return;
    const active = document.activeElement;

    if (root.contains(active) && !active.disabled) return;
    const sibling = active.closest?.("form")?.querySelector("button:enabled");

    (sibling ?? closeButton).focus();
  };

  document.addEventListener(
    "click",
    (event) => {
      if (event.target.closest("[data-cart-open]")) {
        if (event.metaKey || event.ctrlKey || event.shiftKey) return;
        event.preventDefault();
        setOpen(true);
      } else if (event.target.closest("[data-cart-close]")) setOpen(false);
    },
    { signal },
  );

  document.addEventListener(
    "keydown",
    (event) => {
      if (event.key === "Escape") setOpen(false);
    },
    { signal },
  );

  document.addEventListener(
    "cart:open",
    () => {
      setOpen(true);
      setTimeout(announce, ANNOUNCE_DELAY);
    },
    { signal },
  );
  document.addEventListener("htmx:after:swap", keepFocus, { signal });
  onRequestFailure(document, showFailure, { signal });
}
