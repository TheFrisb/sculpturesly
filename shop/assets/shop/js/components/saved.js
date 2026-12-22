import { readStorage, writeStorage } from "../core/storage.js";

const SAVED_KEY = "saved-pieces";
const VIEWED_KEY = "viewed-pieces";
const SAVED_LIMIT = 50;
const VIEWED_LIMIT = 12;
const CHANGE = "saved:change";

const readIds = (key) => {
  const ids = readStorage("localStorage", key, []);
  return Array.isArray(ids) ? ids.filter(Number.isInteger) : [];
};

const announce = () => document.dispatchEvent(new CustomEvent(CHANGE));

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

export function saveButton(button, { signal }) {
  const id = () => Number(button.dataset.save);
  const label = button.querySelector("[data-save-label]");

  const render = () => {
    const saved = readIds(SAVED_KEY).includes(id());
    button.setAttribute("aria-pressed", String(saved));
    label.textContent = saved
      ? button.dataset.savedText
      : button.dataset.saveText;
  };

  button.addEventListener(
    "click",
    () => {
      const saving = button.getAttribute("aria-pressed") !== "true";
      const ids = readIds(SAVED_KEY).filter((saved) => saved !== id());
      if (saving) ids.unshift(id());
      writeStorage("localStorage", SAVED_KEY, ids.slice(0, SAVED_LIMIT));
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
      total ? `${link.dataset.label}, ${total}` : link.dataset.label,
    );
  };

  onChange(render, signal);
  render();
}

export function viewedPiece(element) {
  const id = Number(element.dataset.viewed);
  const ids = readIds(VIEWED_KEY).filter((viewed) => viewed !== id);
  writeStorage("localStorage", VIEWED_KEY, [id, ...ids].slice(0, VIEWED_LIMIT));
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
    if (writeStorage("localStorage", SAVED_KEY, kept)) announce();
  };

  const load = () => {
    const params = new URLSearchParams({
      saved: readIds(SAVED_KEY).join(","),
      viewed: readIds(VIEWED_KEY).join(","),
    });
    window.htmx
      .ajax("GET", `${root.dataset.url}?${params}`, {
        target: root,
        swap: "innerMorph",
      })
      .then(prune)
      .catch(() => {});
  };

  root.addEventListener(
    "click",
    (event) => {
      if (!event.target.closest("[data-viewed-clear]")) return;
      writeStorage("localStorage", VIEWED_KEY, []);
      announce();
    },
    { signal },
  );
  onChange(load, signal);
  load();
}
