import { debounce } from "./dom.js";

const RULE = ["ids", "page", "page_id", "material", "height", "price", "count"];
const LATER = 350;
const AGAIN = 5000;
const LOADING = { state: "loading", total: 0, cards: [], page: null };

export const isPicked = ({ ids }) => ids.length > 0;

/** Finds the pieces that the rows in the text show, by their rule or picked. */
export function createRows(desk) {
  const answers = new Map();
  const asked = new Set();
  const tried = new Set();
  let isCutting = false;
  let results = new Map();
  let walked = null;
  let rule = "";

  function walk() {
    const { doc } = desk.editor.state;
    const before = [...results.values()];
    const shown = new Set();
    const found = new Map();
    let isWhole = true;

    if (desk.get("opening") === "piece" && desk.get("piece"))
      shown.add(desk.get("piece"));
    doc.forEach((node, position) => {
      if (node.type.name !== "pieceRow") return;
      const result = isWhole ? read(node.attrs, shown) : null;
      if (result === null || result.state === "loading") isWhole = false;
      const answer = result ?? before[found.size] ?? LOADING;
      found.set(position, answer);
      answer.cards.forEach(({ id }) => shown.add(id));
    });
    results = found;
    walked = doc;
  }

  function readRule() {
    const rules = [desk.get("opening"), desk.get("piece")];

    desk.editor.state.doc.forEach(({ type, attrs }) => {
      if (type.name === "pieceRow") rules.push(RULE.map((name) => attrs[name]));
    });
    return JSON.stringify(rules);
  }

  function read(attrs, shown) {
    if (!isPicked(attrs) && !attrs.page_id)
      return { ...LOADING, state: "empty" };
    if (isPicked(attrs)) {
      const cards = attrs.ids
        .map((id) => desk.cards.get(`piece:${id}`))
        .filter(Boolean);
      const page = desk.cards.get(`${attrs.page}:${attrs.page_id}`) ?? null;
      return { state: "ready", total: cards.length, cards, page };
    }
    const body = {
      ...Object.fromEntries(RULE.map((name) => [name, attrs[name]])),
      shown: [...shown],
    };
    const key = JSON.stringify(body);
    const known = answers.get(key);
    if (known) return known;
    ask(key, body);
    return LOADING;
  }

  async function ask(key, body) {
    if (asked.has(key) || !desk.isOnline()) return;
    asked.add(key);
    try {
      const { total, cards, page } = await desk.server.post(
        desk.urls.row,
        body,
      );
      for (const card of cards) desk.cards.set(`piece:${card.id}`, card);
      if (page) desk.cards.set(`${page.kind}:${page.id}`, page);
      answers.set(key, { state: "ready", total, cards, page });
    } catch ({ kind, text }) {
      if (kind !== "refused" && kind !== "broken") {
        setTimeout(askAgain, AGAIN, key);
        return;
      }
      answers.set(key, { ...LOADING, state: "failed", text });
    }
    askAgain(key);
  }

  /** Has the pieces cut out that stand in a row as a photo, one after the other. */
  async function cutOut() {
    const card = [...results.values()]
      .flatMap(({ cards }) => cards)
      .find((one) => one.image && !one.cutout && !tried.has(one.id));

    if (isCutting || !card || !desk.isOnline()) return;
    isCutting = true;
    tried.add(card.id);
    try {
      const { cutout } = await desk.server.post(desk.urls.cutout, {
        piece: card.id,
        cut: "usual",
      });
      for (const one of [desk.cards.get(`piece:${card.id}`), card])
        if (one) one.cutout = cutout;
      if (cutout) desk.redraw();
    } catch ({ kind }) {
      if (kind !== "refused" && kind !== "broken" && kind !== "missing") {
        setTimeout(() => tried.delete(card.id), AGAIN);
      }
    }
    isCutting = false;
    cutOut();
  }

  function askAgain(key) {
    asked.delete(key);
    api.refresh();
  }

  const api = {
    refresh() {
      rule = readRule();
      walk();
      desk.redraw();
      desk.events.emit("rows");
      cutOut();
    },
    later: debounce(() => api.refresh(), LATER),
    follow() {
      const next = readRule();
      if (next === rule) return;
      rule = next;
      api.later();
    },
    get(position) {
      if (desk.editor && walked !== desk.editor.state.doc) walk();
      return results.get(position) ?? LOADING;
    },
  };
  return api;
}
