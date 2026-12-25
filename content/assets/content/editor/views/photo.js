import { fill, h, icon, select, setOff, sign } from "../dom.js";
import { ORIGINS, photoName } from "../photo-facts.js";
import { removePhoto, selectNode } from "../parts.js";
import { createArea, createPart, pressArrow, toolButton } from "./part.js";

const HELP =
  "For people who cannot see the picture. Say what they would miss without it.";
const MISSING =
  "Write what the picture shows. Without it the story cannot be published.";
const LEFT_BEHIND =
  "This photo has not left the device where it was chosen. Open the story there, or choose the photo again here.";

/** Shows a photo with its words, and its fields while it is chosen. */
export function photo(desk) {
  return (props) => {
    const { getPos, editor } = props;
    let part = null;
    const image = h("img", { alt: "", draggable: "false" });
    const mark = h("span", { class: "j-mark", hidden: true });
    const open = () => {
      desk.start();
      selectNode(editor.view, getPos());
      desk.openPhoto({ position: getPos() });
    };
    const shot = h(
      "button",
      { type: "button", class: "j-shot", onclick: open },
      image,
      mark,
    );
    const note = h("div", { class: "w-photo-note" });
    const progress = h("p", { class: "w-progress", hidden: true });
    const media = h(
      "div",
      { class: "w-shot", contenteditable: "false" },
      shot,
      progress,
      note,
    );
    const alt = createArea(() => part, "What it shows", "alt", {
      limit: 300,
      step: "the description",
      help: HELP,
      className: "w-alt",
    });
    const missing = h(
      "button",
      {
        type: "button",
        class: "w-missing w-tool",
        tabindex: "-1",
        contenteditable: "false",
        onmousedown: (event) => event.preventDefault(),
        onclick: () => {
          desk.start();
          selectNode(editor.view, getPos());
          alt.control.focus();
        },
      },
      icon("stop"),
      h("span", {}, MISSING),
    );
    const contentDOM = h("figcaption", {});
    const credit = h("small", { class: "j-credit", contenteditable: "false" });
    const origin = select([{ value: "", label: "Choose one" }, ...ORIGINS], {
      onchange: (value) =>
        desk.photos.describe(part.node.attrs.photo, { origin: value }),
    });
    const originField = h(
      "label",
      { class: "w-origin" },
      h("span", { class: "w-label" }, "Where it comes from"),
      origin,
    );
    const warning = h("p", { class: "w-stops", hidden: true });
    const press = (step) => () => pressArrow(desk, dom, getPos(), step);
    const earlier = sign("left", "Move the photo forward", press(-1), {
      "data-move": "-1",
    });
    const later = sign("right", "Move the photo back", press(1), {
      "data-move": "1",
    });
    const settings = toolButton("Settings", open);
    const removeIt = () => removePhoto(editor.view, getPos());
    const remove = sign("close", "Remove the photo", removeIt);
    const tools = h(
      "div",
      { class: "w-photo-tools w-tool", contenteditable: "false" },
      originField,
      warning,
      h("span", { class: "w-moves" }, settings, earlier, later, remove),
    );
    const dom = h(
      "figure",
      { class: "j-picture" },
      media,
      alt.wrapper,
      missing,
      contentDOM,
      credit,
      tools,
    );

    function showMedia({ photo: id, upload }) {
      const card = desk.cards.get(`photo:${id}`);
      const sent = upload ? desk.photos.get(upload) : null;
      const source = card?.image.src ?? sent?.preview ?? "";

      shot.hidden = !source;
      if (source && image.getAttribute("src") !== source) image.src = source;
      if (card) {
        image.width = card.width;
        image.height = card.height;
      }
      shot.classList.toggle(
        "is-piece",
        card?.origin === "supplier" && card.is_on_white,
      );
      mark.textContent = card?.mark ?? "";
      mark.hidden = !card?.mark;
      credit.textContent = card?.credit ?? "";
      credit.hidden = !card?.credit;
      progress.hidden = !sent;
      progress.textContent = sent?.words ?? "";
      showNote({ card, sent });
    }

    let drawnNote = "";

    function showNote({ card, sent }) {
      const isFailed = sent?.state === "failed";
      const key = JSON.stringify([
        !card && !sent,
        isFailed && [sent.id, sent.reason, sent.isRefused],
      ]);

      if (key === drawnNote) return;
      drawnNote = key;
      if (isFailed)
        fill(
          note,
          h("p", {}, sent.reason),
          sent.isRefused
            ? toolButton("Choose another", () =>
                desk.choosePhotos({ replace: getPos() }),
              )
            : toolButton("Try again", () => desk.photos.retry(sent.id)),
          toolButton("Remove", removeIt),
        );
      else if (!card && !sent)
        fill(
          note,
          h("p", {}, LEFT_BEHIND),
          toolButton("Choose it here", () =>
            desk.choosePhotos({ replace: getPos() }),
          ),
          toolButton("Remove", removeIt),
        );
      else fill(note);
      note.hidden = !note.childElementCount;
    }

    return createPart(desk, props, {
      dom,
      contentDOM,
      draw(node, current) {
        part = current;
        const { attrs } = node;
        const card = desk.cards.get(`photo:${attrs.photo}`);
        const place = placeOf(editor.view, getPos);
        const name = photoName(desk, node, place);

        dom.setAttribute(
          "aria-label",
          `Photo ${place.at + 1} of ${place.of}, ${name}`,
        );
        shot.setAttribute("aria-label", `Settings of ${name}`);
        showMedia(attrs);
        alt.draw(node);
        missing.hidden = Boolean(attrs.alt.trim()) || current.isCurrent;
        originField.hidden = !card;
        if (card) origin.value = card.origin;
        warning.textContent = card ? desk.photos.whatIsMissing(card) : "";
        warning.hidden = !warning.textContent;
        setOff(earlier, place.at === 0 && "The photo is already first");
        setOff(later, place.at === place.of - 1 && "The photo is already last");
        earlier.hidden = later.hidden = place.of === 1;
      },
    });
  };
}

function placeOf(view, getPos) {
  try {
    const $at = view.state.doc.resolve(getPos());
    return { at: $at.index(), of: $at.parent.childCount };
  } catch {
    return { at: 0, of: 1 };
  }
}
