import { delegate, emit } from "../core/events.js";
import { lockPage, unlockPage } from "../core/page-lock.js";
import { money, readStorage, writeStorage } from "./lib.js";

const STORAGE_KEY = "cart-mock";
const UNDO_MILLISECONDS = 5000;
const NOTICE_MILLISECONDS = 4000;
let state = { count: 0, subtotal: 0, quantities: {} };

export const cartState = () => state;

export function cart(root, { signal }) {
  const list = root.querySelector("[data-cart-lines]");
  const lines = [...list.children];
  const empty = root.querySelector("[data-cart-empty]");
  const footer = root.querySelector("[data-cart-footer]");
  const notice = root.querySelector("[data-cart-notice]");
  const closeButton = root.querySelector("button[data-cart-close]");
  const removals = new Map();
  let opener = null;
  let noticeTimer = null;

  const quantityOf = (line) => Number(line.dataset.quantity);
  const isRemoved = (line) => "removed" in line.dataset;

  const load = () => {
    if (document.querySelector("[data-order-confirmed]")) {
      for (const line of lines) line.dataset.quantity = 0;
      return;
    }
    const saved = readStorage(sessionStorage, STORAGE_KEY, {});

    for (const line of lines) {
      if (line.dataset.cartLine in saved) {
        line.dataset.quantity = saved[line.dataset.cartLine];
      }
    }
  };

  const save = () => {
    writeStorage(
      sessionStorage,
      STORAGE_KEY,
      Object.fromEntries(
        lines.map((line) => [
          line.dataset.cartLine,
          isRemoved(line) ? 0 : quantityOf(line),
        ]),
      ),
    );
  };

  const render = () => {
    const active = lines.filter(
      (line) => quantityOf(line) > 0 && !isRemoved(line),
    );
    const count = active.reduce((sum, line) => sum + quantityOf(line), 0);
    const subtotal = active.reduce(
      (sum, line) => sum + quantityOf(line) * Number(line.dataset.price),
      0,
    );

    for (const line of lines) {
      const quantity = quantityOf(line);
      const max = Number(line.dataset.max);

      line.hidden = quantity === 0;
      line.querySelector("[data-line-quantity]").textContent = quantity;
      line.querySelector("[data-line-total]").textContent = money(
        quantity * Number(line.dataset.price),
      );
      line.querySelector('[data-line-step="-1"]').disabled = quantity <= 1;
      line.querySelector('[data-line-step="1"]').disabled = quantity >= max;
      line.querySelector("[data-line-limit]").hidden = quantity < max;
    }
    list.hidden = lines.every((line) => line.hidden);
    empty.hidden = !list.hidden;
    footer.hidden = active.length === 0;
    root.querySelector("[data-cart-subtotal]").textContent = money(subtotal);
    root.querySelector("[data-cart-count]").textContent = count
      ? `${count} ${count === 1 ? "piece" : "pieces"}`
      : "Empty";
    for (const badge of document.querySelectorAll("[data-cart-badge]")) {
      badge.textContent = count;
      badge.hidden = count === 0;
      badge
        .closest("[data-cart-open]")
        ?.setAttribute(
          "aria-label",
          `Cart, ${count} ${count === 1 ? "item" : "items"}`,
        );
    }
    state = {
      count,
      subtotal,
      quantities: Object.fromEntries(
        active.map((line) => [line.dataset.cartLine, quantityOf(line)]),
      ),
    };
    emit(document, "cart:change", state);
    save();
  };

  const restore = (line) => {
    clearTimeout(removals.get(line));
    removals.delete(line);
    delete line.dataset.removed;
  };

  const remove = (line) => {
    line.dataset.removed = "";
    removals.set(
      line,
      setTimeout(() => {
        restore(line);
        line.dataset.quantity = 0;
        render();
      }, UNDO_MILLISECONDS),
    );
  };

  const setOpen = (open) => {
    if (open === root.hasAttribute("data-open")) return;
    root.toggleAttribute("data-open", open);
    if (open) {
      lockPage(root, { inert: true, signal });
      closeButton.focus();
    } else {
      unlockPage(root);
      notice.hidden = true;
      opener?.focus();
    }
  };

  const add = (key) => {
    const line = lines.find((candidate) => candidate.dataset.cartLine === key);
    if (!line) return;
    const wasRemoved = isRemoved(line);

    restore(line);
    if (!wasRemoved) {
      line.dataset.quantity = Math.min(
        quantityOf(line) + 1,
        Number(line.dataset.max),
      );
    }
    list.prepend(line);
    list.scrollTop = 0;
    notice.hidden = false;
    clearTimeout(noticeTimer);
    noticeTimer = setTimeout(() => {
      notice.hidden = true;
    }, NOTICE_MILLISECONDS);
  };

  document.addEventListener(
    "click",
    (event) => {
      const openButton = event.target.closest("[data-cart-open]");
      const addButton = event.target.closest("[data-cart-add]");

      if (addButton) add(addButton.dataset.cartAdd);
      if (openButton || addButton) {
        opener = openButton ?? addButton;
        render();
        setOpen(true);
      } else if (event.target.closest("[data-cart-close]")) {
        setOpen(false);
      }
    },
    { signal },
  );

  delegate(
    list,
    "click",
    "[data-cart-line]",
    (event, line) => {
      const step = event.target.closest("[data-line-step]");

      if (step) {
        line.dataset.quantity =
          quantityOf(line) + Number(step.dataset.lineStep);
      } else if (event.target.closest("[data-line-remove]")) {
        remove(line);
      } else if (event.target.closest("[data-line-undo]")) {
        restore(line);
      } else {
        return;
      }
      render();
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

  signal.addEventListener("abort", () => {
    clearTimeout(noticeTimer);
    for (const timer of removals.values()) clearTimeout(timer);
  });

  load();
  render();
}
