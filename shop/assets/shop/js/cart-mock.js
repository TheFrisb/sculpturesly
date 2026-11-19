const cart = document.querySelector("[data-cart]");

if (cart) {
  const STORAGE_KEY = "cart-mock";
  const UNDO_MILLISECONDS = 5000;
  const NOTICE_MILLISECONDS = 4000;
  const list = cart.querySelector("[data-cart-lines]");
  const lines = [...list.children];
  const empty = cart.querySelector("[data-cart-empty]");
  const footer = cart.querySelector("[data-cart-footer]");
  const notice = cart.querySelector("[data-cart-notice]");
  const closeButton = cart.querySelector("button[data-cart-close]");
  const removals = new Map();
  let opener = null;
  let noticeTimer = null;

  const quantityOf = (line) => Number(line.dataset.quantity);
  const isRemoved = (line) => "removed" in line.dataset;
  const money = (amount) =>
    `${amount.toLocaleString("en", { minimumFractionDigits: 2, maximumFractionDigits: 2 })} EUR`;

  const load = () => {
    if (document.querySelector("[data-order-confirmed]")) {
      lines.forEach((line) => {
        line.dataset.quantity = 0;
      });
      return;
    }
    try {
      const saved = JSON.parse(sessionStorage.getItem(STORAGE_KEY)) ?? {};
      lines.forEach((line) => {
        if (line.dataset.cartLine in saved) {
          line.dataset.quantity = saved[line.dataset.cartLine];
        }
      });
    } catch {
      sessionStorage.removeItem(STORAGE_KEY);
    }
  };

  const save = () => {
    const quantities = Object.fromEntries(
      lines.map((line) => [
        line.dataset.cartLine,
        isRemoved(line) ? 0 : quantityOf(line),
      ]),
    );
    try {
      sessionStorage.setItem(STORAGE_KEY, JSON.stringify(quantities));
    } catch {
      return;
    }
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

    lines.forEach((line) => {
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
    });
    list.hidden = lines.every((line) => line.hidden);
    empty.hidden = !list.hidden;
    footer.hidden = active.length === 0;
    cart.querySelector("[data-cart-subtotal]").textContent = money(subtotal);
    cart.querySelector("[data-cart-count]").textContent = count
      ? `${count} ${count === 1 ? "piece" : "pieces"}`
      : "Empty";
    document.querySelectorAll("[data-cart-badge]").forEach((badge) => {
      badge.textContent = count;
      badge.hidden = count === 0;
      badge
        .closest("[data-cart-open]")
        .setAttribute(
          "aria-label",
          `Cart, ${count} ${count === 1 ? "item" : "items"}`,
        );
    });
    document.dispatchEvent(
      new CustomEvent("cart:change", {
        detail: {
          count,
          subtotal,
          quantities: Object.fromEntries(
            active.map((line) => [line.dataset.cartLine, quantityOf(line)]),
          ),
        },
      }),
    );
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
    if (open === cart.hasAttribute("data-open")) return;
    cart.toggleAttribute("data-open", open);
    document.documentElement.classList.toggle("overflow-hidden", open);
    [...document.body.children].forEach((element) => {
      if (element !== cart) element.inert = open;
    });
    if (open) {
      closeButton.focus();
    } else {
      notice.hidden = true;
      opener?.focus();
    }
  };

  const add = (key) => {
    const line = lines.find((candidate) => candidate.dataset.cartLine === key);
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

  document.addEventListener("click", (event) => {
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
  });

  list.addEventListener("click", (event) => {
    const line = event.target.closest("[data-cart-line]");
    const step = event.target.closest("[data-line-step]");

    if (step) {
      line.dataset.quantity = quantityOf(line) + Number(step.dataset.lineStep);
    } else if (event.target.closest("[data-line-remove]")) {
      remove(line);
    } else if (event.target.closest("[data-line-undo]")) {
      restore(line);
    } else {
      return;
    }
    render();
  });

  document.addEventListener("keydown", (event) => {
    if (event.key === "Escape") setOpen(false);
  });

  load();
  render();
}
