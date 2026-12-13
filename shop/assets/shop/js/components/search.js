import { lockPage, unlockPage } from "../core/page-lock.js";
import { readStorage, writeStorage } from "../core/storage.js";

const STORAGE_KEY = "search-recent";
const RECENT_LIMIT = 5;
const MIN_LENGTH = 2;

export function search(dialog, { signal }) {
  const form = dialog.querySelector("form");
  const input = form.elements.q;
  const recent = dialog.querySelector("[data-search-recent]");
  const recentList = dialog.querySelector("[data-search-recent-list]");
  const termTemplate = dialog.querySelector("[data-search-term-template]");

  const loadRecent = () => {
    const saved = readStorage("localStorage", STORAGE_KEY, []);
    return Array.isArray(saved)
      ? saved.filter((term) => typeof term === "string")
      : [];
  };

  const remember = () => {
    const query = input.value.trim();
    if (query.length < MIN_LENGTH) return;

    writeStorage(
      "localStorage",
      STORAGE_KEY,
      [
        query,
        ...loadRecent().filter(
          (term) => term.toLowerCase() !== query.toLowerCase(),
        ),
      ].slice(0, RECENT_LIMIT),
    );
  };

  const renderRecent = () => {
    const terms = loadRecent();

    recentList.replaceChildren(
      ...terms.map((term) => {
        const item = termTemplate.content.cloneNode(true);
        item.querySelector("[data-search-term]").textContent = term;
        return item;
      }),
    );
    recent.hidden = terms.length === 0;
  };

  const setQuery = (query) => {
    input.value = query;
    input.dispatchEvent(new Event("input", { bubbles: true }));
    input.focus();
  };

  const open = () => {
    if (dialog.open) return;
    renderRecent();
    dialog.showModal();
    lockPage(dialog, { signal });
    input.focus();
    input.select();
  };

  document.addEventListener(
    "click",
    (event) => {
      if (event.target.closest("[data-search-open]")) open();
    },
    { signal },
  );

  document.addEventListener(
    "keydown",
    (event) => {
      const typing = event.target.closest?.(
        "input, textarea, select, [contenteditable]",
      );
      const blocked = document.querySelector("[data-cart][data-open]");

      if (event.key === "/" && !typing && !blocked) {
        event.preventDefault();
        open();
      }
    },
    { signal },
  );

  dialog.addEventListener(
    "click",
    (event) => {
      const term = event.target.closest("[data-search-term]");

      if (
        event.target === dialog ||
        event.target.closest("[data-search-close]")
      ) {
        dialog.close();
      } else if (event.target.closest("[data-search-clear]")) {
        setQuery("");
      } else if (event.target.closest("[data-search-recent-clear]")) {
        writeStorage("localStorage", STORAGE_KEY, []);
        renderRecent();
      } else if (term) {
        setQuery(term.textContent.trim());
      } else if (event.target.closest("[data-search-results] a")) {
        remember();
      }
    },
    { signal },
  );

  dialog.addEventListener("close", () => unlockPage(dialog), { signal });

  form.addEventListener(
    "submit",
    (event) => {
      if (input.value.trim().length < MIN_LENGTH) {
        event.preventDefault();
      } else {
        remember();
      }
    },
    { signal },
  );
}
