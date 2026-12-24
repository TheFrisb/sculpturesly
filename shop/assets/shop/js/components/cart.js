import { onCloseRequest } from "../core/close-request.js";
import { onRequestFailure } from "../core/events.js";
import { lockPage, unlockPage } from "../core/page-lock.js";

const ANNOUNCE_DELAY = 300;

export function cart(root, { signal }) {
  const region = root.querySelector("[data-cart-region]");
  const title = root.querySelector("[data-cart-title]");
  const refresher = root.querySelector("[data-cart-refresh]");
  const closeButton = root.querySelector("button[data-cart-close]");
  let opener = null;
  let stopWatching = null;

  const isOpen = () => root.hasAttribute("data-open");

  const clearNotices = () => {
    const error = root.querySelector("[data-cart-error]");

    error?.replaceChildren();
    error?.removeAttribute("data-shown");
    root.querySelector("[data-cart-status]")?.replaceChildren();
    if (root.querySelector("[data-cart-removed]")) {
      refresher.dispatchEvent(new CustomEvent("cart:stale"));
    }
    title.textContent = title.dataset.cartTitle;
  };

  const announce = () => {
    const status = root.querySelector("[data-cart-status]");

    status?.replaceChildren(...status.childNodes);
  };

  const showChanged = () => {
    root
      .querySelector("[data-cart-changed]")
      ?.scrollIntoView({ block: "nearest" });
  };

  const setOpen = (open) => {
    if (open === isOpen()) return;
    root.toggleAttribute("data-open", open);
    if (open) {
      opener = document.activeElement;
      lockPage(root, { inert: true, signal });
      stopWatching = onCloseRequest(() => setOpen(false), { signal });
      closeButton.focus();
    } else {
      stopWatching?.();
      stopWatching = null;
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
    const { sourceElement } = event.detail.ctx;

    if (sourceElement === refresher) return;
    const error = root.querySelector("[data-cart-error]");

    event.stopPropagation();
    if (root.contains(sourceElement)) sourceElement.closest("form")?.reset();
    error.textContent = error.dataset.failure;
    error.toggleAttribute("data-shown", true);
    setOpen(true);
    error.scrollIntoView({ block: "nearest" });
  };

  const keepFocus = (event) => {
    if (!isCartRequest(event) || !isOpen()) return;
    const undo = root.querySelector("[data-cart-undo]");
    const active = document.activeElement;

    if (undo) {
      undo.focus();
      return;
    }
    if (active !== root && root.contains(active) && !active.disabled) return;
    const row =
      active.closest?.("form") ?? root.querySelector("[data-cart-changed]");

    (row?.querySelector("button:enabled") ?? closeButton).focus();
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
    "cart:open",
    () => {
      setOpen(true);
      showChanged();
      setTimeout(announce, ANNOUNCE_DELAY);
    },
    { signal },
  );
  document.addEventListener("htmx:after:swap", keepFocus, { signal });
  onRequestFailure(document, showFailure, { signal });
}
