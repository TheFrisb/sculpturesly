import { count } from "./dom.js";
import { cardKey, listLinks } from "./links.js";

const LINKED = new Set(["category", "collection"]);
const STEP = "the pages in the shop";

const isSame = (page) => (other) =>
  other.kind === page.kind && other.id === page.id;

/** Reads and changes the pages in the shop that the story is about. */
export function createPages(desk) {
  const listChosen = () => desk.get("pages");

  function listMentioned() {
    const { doc } = desk.editor.state;
    const found = [];

    doc.forEach(({ type, attrs }) => {
      if (type.name === "pieceRow" && attrs.page_id)
        found.push({ kind: attrs.page, id: attrs.page_id });
    });
    for (const { attrs } of listLinks(doc))
      if (LINKED.has(attrs.kind)) found.push(attrs);
    return found;
  }

  const describe = ({ kind, id }, values) => ({
    kind,
    id,
    is_about: true,
    is_on_pieces: false,
    ...listChosen().find(isSame({ kind, id })),
    ...values,
  });

  function listPages() {
    const pages = new Map();

    for (const page of [
      ...listMentioned(),
      ...listChosen().filter(({ is_about: isAbout }) => isAbout),
    ])
      if (!pages.has(cardKey(page))) pages.set(cardKey(page), describe(page));
    return [...pages.values()];
  }

  function setPage(page, values) {
    const rows = listChosen();
    const row = describe(page, values);
    const next = rows.some(isSame(page))
      ? rows.map((other) => (isSame(page)(other) ? row : other))
      : [...rows, row];

    desk.set("pages", next, STEP);
  }

  function addPage(card) {
    desk.cards.set(cardKey(card), card);
    setPage(card, { is_about: true });
    desk.say(`Added: ${card.name}`);
  }

  function removePage(page) {
    if (listMentioned().some(isSame(page)))
      return setPage(page, { is_about: false, is_on_pieces: false });
    const next = listChosen().filter((other) => !isSame(page)(other));
    return desk.set("pages", next, STEP);
  }

  /** Names the places outside the Journal where the shop shows the story. */
  function listPlaces() {
    const { pages, reach } = desk.review;
    const about = pages.filter(({ is_about: isAbout }) => isAbout).length;

    return [
      about && count(about, "1 page in the shop", "{n} pages in the shop"),
      reach &&
        count(reach, "the page of 1 piece", "the pages of up to {n} pieces"),
    ].filter(Boolean);
  }

  return {
    listPlaces,
    nameOf: (page) =>
      desk.cards.get(cardKey(page))?.name || "A page in the shop",
    listPages,
    setPage,
    addPage,
    removePage,
  };
}
