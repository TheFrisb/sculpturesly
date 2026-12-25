export const ORIGINS = [
  { value: "own", label: "Our own photo" },
  { value: "supplier", label: "The supplier's photo of a piece" },
  { value: "museum", label: "A museum, a library or Wikimedia Commons" },
  { value: "generated", label: "Made with AI" },
  { value: "scene", label: "A real photo of a piece in a room made with AI" },
];

export const LICENCES = [
  { value: "", label: "Choose one" },
  { value: "free", label: "Free of rights (CC0 or public domain)" },
  { value: "by-4.0", label: "CC BY 4.0" },
  { value: "by-3.0", label: "CC BY 3.0" },
  { value: "by-2.5", label: "CC BY 2.5" },
  { value: "by-2.0", label: "CC BY 2.0" },
  { value: "by-sa-4.0", label: "CC BY-SA 4.0" },
  { value: "by-sa-3.0", label: "CC BY-SA 3.0" },
  { value: "by-sa-2.5", label: "CC BY-SA 2.5" },
  { value: "by-sa-2.0", label: "CC BY-SA 2.0" },
  { value: "unrestricted", label: "No known restrictions" },
];

/** Names a photo by its title, its description or its file. */
export function photoName(desk, node, { at = 0 } = {}) {
  const card = desk.cards.get(`photo:${node.attrs.photo}`);
  const sent = desk.photos.get(node.attrs.upload);

  return (
    node.firstChild?.textContent.trim() ||
    card?.title ||
    card?.name ||
    sent?.name ||
    `photo ${at + 1}`
  );
}

/** Says what a photo still needs before it can go public. */
export function whatIsMissing(card) {
  if (!card.origin) return "Say where the photo comes from. Readers are told.";
  if (card.origin === "museum" && !(card.holder && card.licence))
    return "Name the museum and the licence. They stand under the picture.";
  if (card.origin === "scene" && !card.product)
    return "Name the piece. Its height stands under the picture.";
  return "";
}

export const newPhoto = ({ card, upload }) => ({
  type: "photo",
  attrs: {
    photo: card?.id ?? null,
    alt: card?.alt ?? "",
    upload: upload?.id ?? null,
  },
  content: [{ type: "photoTitle" }, { type: "photoLine" }],
});
