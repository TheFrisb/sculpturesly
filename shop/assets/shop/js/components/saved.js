import { delegate, emit, onRequestFailure } from "../core/events.js";
import { readList, writeList } from "../core/storage.js";

const SAVED_KEY = "saved-pieces";
const VIEWED_KEY = "viewed-pieces";
const SAVED_LIMIT = 50;
const VIEWED_LIMIT = 12;
const CHANGE = "saved:change";

const readIds = (key) => readList(key, Number.isInteger);

const announce = () => emit(document, CHANGE);

const onChange = (handler, signal) => {
  document.addEventListener(CHANGE, handler, { signal });
  window.addEventListener(
    "storage",
    (event) => {
      if (event.key === SAVED_KEY || event.key === VIEWED_KEY) handler();
    },
    { signal },
  );
};

export function savePieces(pieces) {
  const others = readIds(SAVED_KEY).filter((id) => !pieces.includes(id));
  writeList(SAVED_KEY, [...pieces, ...others].slice(0, SAVED_LIMIT));
  announce();
}

export function saveButton(button, { signal }) {
  const id = () => Number(button.dataset.save);
  const label = button.querySelector("[data-save-label]");

  const render = () => {
    const saved = readIds(SAVED_KEY).includes(id());
    if (button.hasAttribute("aria-pressed")) {
      button.setAttribute("aria-pressed", String(saved));
    }
    label.textContent = saved
      ? button.dataset.savedText
      : button.dataset.saveText;
  };

  button.addEventListener(
    "click",
    () => {
      const saving = !readIds(SAVED_KEY).includes(id());
      const ids = readIds(SAVED_KEY).filter((saved) => saved !== id());
      if (saving) ids.unshift(id());
      writeList(SAVED_KEY, ids.slice(0, SAVED_LIMIT));
      button.toggleAttribute("data-pop", saving);
      announce();
    },
    { signal },
  );
  button.addEventListener(
    "animationend",
    () => button.removeAttribute("data-pop"),
    { signal },
  );
  onChange(render, signal);
  render();
}

export function savedLink(link, { signal }) {
  const count = link.querySelector("[data-saved-count]");

  const render = () => {
    const total = readIds(SAVED_KEY).length;
    count.textContent = total;
    count.hidden = total === 0;
    link.setAttribute(
      "aria-label",
      total
        ? `Saved, ${total} ${total === 1 ? "piece" : "pieces"}`
        : link.dataset.label,
    );
  };

  onChange(render, signal);
  render();
}

export function savedRow(row, { signal }) {
  const count = row.querySelector("[data-saved-count]");

  const render = () => {
    const total = readIds(SAVED_KEY).length;

    count.textContent = total === 1 ? "1 piece" : `${total} pieces`;
    row.hidden = total === 0;
  };

  onChange(render, signal);
  render();
}

export function viewedPiece(element) {
  const id = Number(element.dataset.viewed);
  const ids = readIds(VIEWED_KEY).filter((viewed) => viewed !== id);
  writeList(VIEWED_KEY, [id, ...ids].slice(0, VIEWED_LIMIT));
}

export function savedLists(root, { signal }) {
  const prune = () => {
    const missing = root.querySelector("[data-saved-missing]")?.dataset
      .savedMissing;
    if (!missing) return;
    const gone = new Set(missing.split(",").map(Number));
    const ids = readIds(SAVED_KEY);
    if (!ids.some((id) => gone.has(id))) return;
    const kept = ids.filter((id) => !gone.has(id));
    if (writeList(SAVED_KEY, kept)) announce();
  };

  const keepFocus = (place) => {
    if (root.contains(document.activeElement)) return;
    const buttons = [...root.querySelectorAll("[data-save]")];
    const next = place < 0 ? null : (buttons[place] ?? buttons.at(-1));
    (next ?? root.querySelector("[data-saved-title]")).focus();
  };

  const load = () => {
    const { activeElement } = document;
    const hadFocus = root.contains(activeElement);
    const place = [...root.querySelectorAll("[data-save]")].indexOf(
      activeElement,
    );
    const params = new URLSearchParams({
      saved: readIds(SAVED_KEY).join(","),
      viewed: readIds(VIEWED_KEY).join(","),
    });
    window.htmx
      .ajax("GET", `${root.dataset.url}?${params}`, {
        source: root,
        target: root,
        swap: "innerMorph",
      })
      .then(() => {
        prune();
        if (hadFocus) keepFocus(place);
      });
  };

  const showFailure = (event) => {
    const message = root.querySelector("[data-saved-failure]");
    if (!message) return;
    event.stopPropagation();
    message.hidden = false;
  };

  delegate(
    root,
    "click",
    "[data-viewed-clear]",
    () => {
      writeList(VIEWED_KEY, []);
      announce();
    },
    { signal },
  );
  onRequestFailure(root, showFailure, { signal });
  onChange(load, signal);
  load();
}
