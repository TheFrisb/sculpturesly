import { h } from "../dom.js";
import { pick } from "../finder.js";
import { removePart } from "../parts.js";
import { createHead, createPart, toolButton } from "./part.js";

const PHOTO_KINDS = new Set(["photo", "picture"]);

function describeGap({ kind, text }) {
  if (kind === "photo") return `Your own photo: ${text}`;
  return text || "A picture from another site was not copied.";
}

/** Shows a place that a draft left open, with what is meant to stand there. */
export function gap(desk) {
  return (props) => {
    const { getPos, editor } = props;
    const words = h("p", { class: "w-gap-words" });
    const add = toolButton("Add a photo", () =>
      desk.choosePhotos({ instead: getPos() }),
    );
    const another = toolButton("Choose another", chooseAnother);
    const leave = toolButton("", () => removePart(editor.view, getPos()));
    const head = createHead(desk, props);
    const dom = h(
      "div",
      { class: "w-gap" },
      head.dom,
      h(
        "div",
        { class: "w-gap-body", contenteditable: "false" },
        words,
        h("span", { class: "w-moves" }, add, another, leave),
      ),
    );

    async function chooseAnother() {
      const { kind } = editor.state.doc.nodeAt(getPos()).attrs;
      const isPiece = kind === "piece";
      const card = await pick(desk, {
        title: isPiece ? "Choose a piece" : "Choose a page",
        kinds: [isPiece ? "piece" : "page"],
      });
      if (!card) return;
      const { tr, schema } = editor.state;
      const position = getPos();
      const row = schema.nodes.pieceRow.create(
        isPiece ? { ids: [card.id] } : { page: card.kind, page_id: card.id },
      );
      tr.replaceWith(position, position + 1, row);
      editor.view.dispatch(tr.setMeta("step", "the new part"));
      desk.select(position);
    }

    return createPart(desk, props, {
      dom,
      head,
      draw({ attrs }) {
        const isPhoto = PHOTO_KINDS.has(attrs.kind);

        words.textContent = describeGap(attrs);
        add.hidden = !isPhoto;
        another.hidden = isPhoto;
        leave.textContent = isPhoto ? "Leave it out" : "Take it out";
      },
    });
  };
}
