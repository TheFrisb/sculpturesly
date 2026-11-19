import { lockPage, unlockPage } from "../core/page-lock.js";
import { readStorage, writeStorage } from "./lib.js";

const STORAGE_KEY = "search-recent";
const RECENT_LIMIT = 5;
const PRODUCT_LIMIT = 4;
const SUGGESTION_LIMIT = 4;
const MIN_LENGTH = 2;

export function search(dialog, { signal }) {
  const form = dialog.querySelector("form");
  const input = form.elements.q;
  const idle = dialog.querySelector("[data-search-idle]");
  const none = dialog.querySelector("[data-search-none]");
  const results = dialog.querySelector("[data-search-results]");
  const suggestionSection = dialog.querySelector("[data-search-suggestions]");
  const foundSection = dialog.querySelector("[data-search-found]");
  const suggestions = [...dialog.querySelectorAll("[data-search-suggestion]")];
  const products = [...dialog.querySelectorAll("[data-search-product]")];
  const all = dialog.querySelector("[data-search-all]");
  const count = dialog.querySelector("[data-search-count]");
  const queries = [...dialog.querySelectorAll("[data-search-query]")];
  const recent = dialog.querySelector("[data-search-recent]");
  const recentList = dialog.querySelector("[data-search-recent-list]");
  const termTemplate = dialog.querySelector("[data-search-term-template]");

  const words = (text) =>
    text
      .toLowerCase()
      .split(/[^\p{L}\p{N}]+/u)
      .filter(Boolean);

  const matches = (item, tokens) => {
    const keywords = words(item.dataset.keywords);
    return tokens.every((token) =>
      keywords.some((keyword) => keyword.startsWith(token)),
    );
  };

  const highlight = (item, tokens) => {
    const label = item.matches("[data-search-label]")
      ? item
      : item.querySelector("[data-search-label]");
    const parts = label.dataset.searchLabel.split(/([\p{L}\p{N}]+)/u);

    label.replaceChildren(
      ...parts.flatMap((part) => {
        const length = Math.max(
          0,
          ...tokens
            .filter((token) => part.toLowerCase().startsWith(token))
            .map((token) => token.length),
        );
        if (!length) return [part];
        const mark = document.createElement("mark");
        mark.textContent = part.slice(0, length);
        return [mark, part.slice(length)];
      }),
    );
  };

  const show = (items, matched, limit, tokens) => {
    const visible = matched.slice(0, limit);

    for (const item of items) item.hidden = !visible.includes(item);
    for (const item of visible) highlight(item, tokens);
  };

  const loadRecent = () => {
    const saved = readStorage(localStorage, STORAGE_KEY, []);
    return Array.isArray(saved)
      ? saved.filter((term) => typeof term === "string")
      : [];
  };

  const remember = () => {
    const query = input.value.trim();
    if (query.length < MIN_LENGTH) return;

    writeStorage(
      localStorage,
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

  const update = () => {
    const query = input.value.trim();
    const tokens = words(query);
    const searching = query.length >= MIN_LENGTH && tokens.length > 0;
    const found = searching
      ? products.filter((product) => matches(product, tokens))
      : [];
    const suggested = searching
      ? suggestions.filter((suggestion) => matches(suggestion, tokens))
      : [];
    const hasResults = found.length > 0 || suggested.length > 0;

    show(products, found, PRODUCT_LIMIT, tokens);
    show(suggestions, suggested, SUGGESTION_LIMIT, tokens);
    suggestionSection.hidden = suggested.length === 0;
    foundSection.hidden = found.length === 0;
    results.hidden = !hasResults;
    idle.hidden = hasResults;
    none.hidden = !searching || hasResults;
    for (const element of queries) element.textContent = query;
    count.textContent = `${found.length} ${found.length === 1 ? "result" : "results"}`;
    all.href = `${form.action}?q=${encodeURIComponent(query)}`;
  };

  const setQuery = (query) => {
    input.value = query;
    update();
    input.focus();
  };

  const open = () => {
    if (dialog.open) return;
    renderRecent();
    update();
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
        localStorage.removeItem(STORAGE_KEY);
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
  input.addEventListener("input", update, { signal });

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
