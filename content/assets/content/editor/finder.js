import { count, fill, h, icon, nextId } from "./dom.js";
import { openDialog } from "./dialog.js";
import { cardKey } from "./links.js";

const WAIT = 160;
const MORE = 50;
const ADDRESS =
  /^(https?:\/\/|mailto:|tel:)\S+$|^[\p{L}\p{N}_-]+(\.[\p{L}\p{N}_-]+)*\.\p{L}{2,}([/?#]\S*)?$/iu;
const NAMES = {
  page: "Pages in the shop",
  piece: "Pieces",
  story: "Stories",
  address: "Another site",
};
const SPOKEN = { page: "page in the shop", piece: "piece", story: "story" };
const NOTHING =
  "Nothing matches “{words}”. Type part of a name or a SKU, or paste an address.";

const encode = (text) =>
  text.trim().replace(/[[\]\s\p{Cc}]/gu, (sign) => encodeURIComponent(sign));

/** Completes an address that was typed without its beginning. */
export function toAddress(text) {
  const address = encode(text);

  return /^(https?:|mailto:|tel:)/i.test(address)
    ? address
    : `https://${address}`;
}

/** Returns the whole address that a field holds, "" when it holds none. */
export function readAddress(text) {
  const address = toAddress(text);

  return ADDRESS.test(encode(text)) && URL.canParse(address) ? address : "";
}

export const isAddress = (text) =>
  !/\s/.test(text.trim()) && readAddress(text) !== "";

function describeState(card) {
  if (card.kind !== "piece") return "";
  return (
    { sold_out: "Sold out", gone: "No longer for sale" }[card.state] ??
    "In stock"
  );
}

/** Draws a page, a piece or a story as it stands in a list. */
export function drawCard(card) {
  const state = describeState(card);

  return [
    h(
      "span",
      { class: "w-card-picture" },
      card.image ? h("img", { src: card.image.src, alt: "" }) : null,
    ),
    h(
      "span",
      { class: "w-card-words" },
      h("strong", {}, card.name),
      h("small", {}, [card.line, state].filter(Boolean).join(", ")),
    ),
  ];
}

/** Finds what an address of the shop leads to. */
export async function resolveAddress(desk, address) {
  let url;
  try {
    url = new URL(address, location.origin);
  } catch {
    return null;
  }
  const isOurs =
    url.host === location.host || /(^|\.)sculpturesly\.com$/.test(url.host);
  const [, section, slug] = url.pathname.split("/");
  const kind = {
    product: "piece",
    category: "page",
    collection: "page",
    blog: "story",
  }[section];
  if (!isOurs || !kind || !slug) return null;
  const words = slug.replace(/-\d+$/, "").replaceAll("-", " ");
  const { groups } = await desk.server.get(desk.urls.search, {
    q: words,
    kinds: kind,
    limit: MORE,
  });
  const cards = groups.flatMap((group) => group.cards);

  return cards.find((card) => card.url.split("?")[0] === url.pathname) ?? null;
}

/** Shows what the shop finds for the typed words, by kind. */
export function createResults(
  desk,
  { kinds, onpick, onchange, isReachable = false },
) {
  const memory = new Map();
  const listId = nextId();
  const hasAddress = kinds.includes("address");
  const asked = kinds.filter((kind) => kind !== "address").join(",");
  const list = h("div", {
    id: listId,
    class: "w-results",
    role: "listbox",
    tabindex: isReachable ? "0" : null,
    "aria-label": "Results",
  });
  const note = h("p", { class: "w-none", hidden: true });
  const element = h("div", { class: "w-found" }, list, note);
  let rows = [];
  let active = -1;
  let timer = 0;
  let control = null;
  let words = "";
  let isWaiting = false;

  function mark(index, { isScrolled = true } = {}) {
    active = rows.length ? (index + rows.length) % rows.length : -1;
    rows.forEach(({ row }, at) =>
      row.setAttribute("aria-selected", String(at === active)),
    );
    if (isScrolled) rows[active]?.row.scrollIntoView({ block: "nearest" });
    onchange?.({ id: rows[active]?.row.id ?? "", card: api.card });
  }

  function createRow(card, children, run) {
    const row = h(
      "div",
      {
        id: nextId(),
        class: "w-row",
        role: "option",
        "aria-selected": "false",
        onclick: run,
        onpointermove: () => {
          const at = rows.findIndex((entry) => entry.row === row);
          if (at !== active) mark(at, { isScrolled: false });
        },
      },
      children,
    );

    row.addEventListener("pointerdown", (event) => event.preventDefault());
    rows.push({ row, card, run });
    return row;
  }

  function show({ groups, hidden }, isMore) {
    const total = groups.reduce((sum, group) => sum + group.count, 0);

    isWaiting = false;
    rows = [];
    fill(
      list,
      groups.map(({ kind, cards, count: all }) => {
        const id = nextId();
        return h(
          "div",
          { role: "group", "aria-labelledby": id },
          h("p", { id, class: "w-group" }, NAMES[kind]),
          cards.map((card) =>
            createRow(card, drawCard(card), () => onpick(card)),
          ),
          all > cards.length && !isMore
            ? createRow(
                null,
                h("span", { class: "w-more-rows" }, `Show all ${all}`),
                () => search(words, { isMore: true, kind }),
              )
            : null,
        );
      }),
    );
    note.hidden = groups.length > 0 || !words;
    note.textContent = hidden
      ? `${hidden} is not shown in the shop's lists, so a story cannot link to it.`
      : NOTHING.replace("{words}", words);
    list.hidden = !groups.length;
    mark(0);
    list.scrollTop = 0;
    const [first] = rows;
    desk.say(
      first?.card
        ? `${total} found. First: ${[first.card.name, SPOKEN[groups[0].kind], first.card.line].filter(Boolean).join(", ")}`
        : note.hidden
          ? ""
          : note.textContent,
    );
  }

  function addressGroup(text) {
    const address = toAddress(text);

    return {
      kind: "address",
      count: 1,
      cards: [
        {
          kind: "address",
          id: null,
          address,
          name: `Link to ${text}`,
          line: "",
          image: null,
          state: "",
        },
      ],
    };
  }

  async function search(text, { isMore = false } = {}) {
    words = text.trim();
    control?.abort();
    clearTimeout(timer);
    isWaiting = Boolean(words);
    if (!words) {
      rows = [];
      fill(list);
      list.hidden = true;
      note.hidden = true;
      return mark(-1);
    }
    const isLink = hasAddress && isAddress(words);
    const key = `${isMore}:${words.toLowerCase()}`;
    const known = memory.get(key);
    if (known) return show(known, isMore);
    control = new AbortController();
    const { signal } = control;
    try {
      const card = isLink
        ? await resolveAddress(desk, toAddress(words)).catch(() => null)
        : null;
      const found = isLink
        ? { groups: card ? [groupOf(card)] : [addressGroup(words)], hidden: "" }
        : await desk.server.get(
            desk.urls.search,
            {
              q: words,
              kinds: asked,
              limit: isMore ? MORE : null,
              without: desk.id,
            },
            { signal },
          );
      if (signal.aborted) return;
      memory.set(key, found);
      show(found, isMore);
    } catch (error) {
      if (error.kind === "stopped") return;
      isWaiting = false;
      rows = [];
      fill(list);
      list.hidden = true;
      note.hidden = false;
      note.textContent =
        {
          offline: "Needs a connection",
          signed_out: "You are signed out",
          challenge: "The security check is due again",
        }[error.kind] ?? "The shop does not answer. Try again.";
      mark(-1);
      if (error.kind !== "silent") desk.block(error.kind);
    }
  }

  const api = {
    element,
    listId,
    search,
    later(text) {
      clearTimeout(timer);
      isWaiting = true;
      timer = setTimeout(() => search(text), WAIT);
    },
    move: (step) => mark(active + step),
    /** Takes the marked row, but none that was found for words typed before. */
    pick() {
      if (!isWaiting) rows[active]?.run();
    },
    get card() {
      return rows[active]?.card ?? null;
    },
    get isEmpty() {
      return rows.length === 0 && !isWaiting;
    },
    stop() {
      clearTimeout(timer);
      control?.abort();
    },
  };
  return api;
}

const groupOf = (card) => ({
  kind: ["category", "collection"].includes(card.kind) ? "page" : card.kind,
  count: 1,
  cards: [card],
});

/** Makes the field above the results; the arrow keys move through them. */
export function createSearchBox(results, { label, value = "" }) {
  const input = h("input", {
    type: "text",
    role: "combobox",
    class: "w-input",
    autocomplete: "off",
    autocapitalize: "off",
    spellcheck: "false",
    enterkeyhint: "done",
    "aria-expanded": "true",
    "aria-autocomplete": "list",
    "aria-controls": results.listId,
    oninput: () => results.later(input.value),
    onkeydown: (event) => {
      const step = { ArrowDown: 1, ArrowUp: -1 }[event.key];
      if (step) {
        event.preventDefault();
        results.move(step);
      } else if (event.key === "Enter" && !event.isComposing) {
        event.preventDefault();
        results.pick();
      }
    },
  });

  input.id = nextId();
  input.value = value;
  return {
    input,
    element: h(
      "div",
      { class: "w-field" },
      h("label", { class: "w-label", for: input.id }, label),
      h("div", { class: "w-search" }, icon("search"), input),
    ),
  };
}

const FIELD_LABELS = {
  "page,piece,story,address": "Find a page, a piece or a story",
  piece: "Find a piece by its name or SKU",
  page: "Find a page in the shop",
  story: "Find a story",
};

/** Opens a window to find one thing and returns its card, or null. */
export function pick(desk, { title, kinds, query = "", before = null }) {
  return new Promise((resolve) => {
    let chosen = null;
    const results = createResults(desk, {
      kinds,
      onpick(card) {
        chosen = card;
        if (card.id) desk.cards.set(cardKey(card), card);
        dialog.close();
      },
      onchange: ({ id }) =>
        id
          ? box.input.setAttribute("aria-activedescendant", id)
          : box.input.removeAttribute("aria-activedescendant"),
    });
    const box = createSearchBox(results, {
      label: FIELD_LABELS[kinds.join(",")] ?? "Search",
      value: query,
    });
    const dialog = openDialog({
      title,
      name: "is-finder",
      body: [before, box.element, results.element],
      focus: box.input,
      onclose() {
        results.stop();
        resolve(chosen);
      },
    });

    box.input.select();
    if (query) results.search(query);
  });
}
