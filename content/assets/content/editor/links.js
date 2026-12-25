const GONE = new Set(["gone", "closed"]);

/** Lists the links of a text with their words and their places. */
export function listLinks(doc) {
  const links = [];

  doc.descendants((node, position) => {
    if (!node.isText) return;
    const mark = node.marks.find(({ type }) => type.name === "link");
    if (!mark) return;
    const last = links.at(-1);
    if (last?.to === position && mark.eq(last.mark)) {
      last.to += node.nodeSize;
      last.words += node.text;
    } else
      links.push({
        mark,
        attrs: mark.attrs,
        from: position,
        to: position + node.nodeSize,
        words: node.text,
      });
  });
  return links;
}

export const cardKey = ({ kind, id }) => `${kind}:${id}`;

/** Says whether a link leads nowhere. */
export function isDead(desk, attrs) {
  if (attrs.kind === "address") return !attrs.address || attrs.address === "#";
  const card = desk.cards.get(cardKey(attrs));

  return !card || GONE.has(card.state);
}

/** Returns what a link to a card keeps. */
export function linkAttributes(card) {
  return card.kind === "address"
    ? { kind: "address", id: null, address: card.address }
    : { kind: card.kind, id: card.id, address: "" };
}

/** Returns the link at the cursor or around the chosen words. */
export function findLink({ doc, selection }) {
  const { from, to } = selection;

  return (
    listLinks(doc).find((link) =>
      from === to
        ? link.from < from && from < link.to
        : link.from <= from && to <= link.to,
    ) ?? null
  );
}
