import { fill, h } from "../dom.js";
import { firstSentence } from "../story.js";

/** Shows the card of the story as the lists show it. */
export function createSample(desk) {
  const element = h("div", { class: "w-sample j-page" });

  return {
    element,
    draw() {
      const { topic } = desk;
      const opening = desk.get("opening");
      const piece = desk.cards.get(`piece:${desk.get("piece")}`);
      const photo = desk.cards.get(`photo:${desk.get("photo")}`);
      const cutout =
        desk.get("cut") === "photo" ? null : desk.opening.readCutout()?.cutout;
      const line = desk.review.line || firstSentence(desk.get("standfirst"));
      const key = JSON.stringify([
        desk.get("title"),
        line,
        topic,
        opening,
        piece?.id,
        photo?.id,
        photo?.focus_x,
        photo?.focus_y,
        cutout?.small,
      ]);
      if (element.dataset.drawn === key) return;
      element.dataset.drawn = key;
      const isPiece = opening === "piece" && piece;
      const source = isPiece
        ? (cutout?.small ?? piece.image?.src)
        : opening === "photo"
          ? photo?.image.src
          : null;
      element.className = `w-sample j-page t-${topic?.colour ?? "green"}`;
      fill(
        element,
        h(
          "span",
          { class: `w-sample-picture ${isPiece && cutout ? "is-cut" : ""}` },
          source
            ? h("img", {
                src: source,
                alt: "",
                style:
                  photo && !isPiece
                    ? `object-position: ${photo.focus_x}% ${photo.focus_y}%`
                    : null,
              })
            : h(
                "span",
                { class: "w-sample-words" },
                desk.get("title") || "Title",
              ),
        ),
        h(
          "span",
          { class: "w-sample-text" },
          h("strong", { class: "j-name" }, desk.get("title") || "Title"),
          h("span", { class: "j-answer" }, line),
          h("span", { class: "j-meta" }, topic?.name ?? ""),
        ),
      );
    },
  };
}
