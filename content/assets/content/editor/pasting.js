import { count } from "./dom.js";
import { leaveSelectedPart } from "./behaviour.js";
import { isAddress, resolveAddress, toAddress } from "./finder.js";
import { cardKey, linkAttributes, listLinks } from "./links.js";
import { findBlock, isPart, putCursor } from "./parts.js";
import { cleanPastedHtml, toFile } from "./paste.js";

const PASTED_PHOTO = "Pasted photo";

const isPicture = ({ type }) => type.startsWith("image/");

const hasWords = (html) =>
  new DOMParser().parseFromString(html, "text/html").body.textContent.trim();

/** Takes in what is pasted or dropped: words, addresses and photos. */
export function createPasting(desk) {
  function handlePaste(view, { clipboardData }) {
    if (!clipboardData) return false;
    const files = [...clipboardData.files].filter(isPicture);
    const html = clipboardData.getData("text/html");
    const plain = clipboardData.getData("text/plain").trim();

    desk.start();
    if (files.length && !plain && !hasWords(html)) {
      addFiles(files);
      return true;
    }
    leaveSelectedPart(view);
    if (plain && isOneLine(view.state)) {
      const line = plain.replace(/\s*\n+\s*/g, " ");
      view.dispatch(view.state.tr.insertText(line).scrollIntoView());
      return true;
    }
    if (!isAddress(plain) || !desk.links.canLink(view.state)) return false;
    pasteAddress(plain);
    return true;
  }

  function isOneLine({ selection: { $from } }) {
    return isPart($from.node(1)) || $from.parent.type.name === "heading";
  }

  function pasteAddress(text) {
    const { state } = desk.editor;
    const { from, to } = state.selection;
    const words = state.doc.textBetween(from, to, " ");
    const address = toAddress(text);

    desk.links.put(
      { kind: "address", id: null, name: text, address, line: "" },
      { from, to, words },
    );
    const link = listLinks(desk.editor.state.doc).find(
      (one) => one.from === from && one.attrs.address === address,
    );
    if (link && desk.isOnline()) nameAddress(link, Boolean(words));
  }

  async function nameAddress({ words, attrs: { address } }, isNamed) {
    const found = await resolveAddress(desk, address).catch(() => null);
    const { state, view } = desk.editor;
    const link = listLinks(state.doc).find(
      (one) => one.attrs.address === address && one.words === words,
    );
    if (!found || !link) return;
    const { tr, schema, selection } = state;
    const name = isNamed ? words : found.name;
    const mark = schema.marks.link.create(linkAttributes(found));

    desk.cards.set(cardKey(found), found);
    tr.replaceWith(link.from, link.to, schema.text(name, [mark]));
    if (selection.empty && selection.from === link.to)
      tr.setSelection(
        selection.constructor.near(tr.doc.resolve(link.from + name.length), -1),
      );
    view.dispatch(tr.setMeta("step", "the link"));
    desk.redraw();
  }

  async function addFiles(files, position = null) {
    if (position !== null)
      putCursor(desk.editor.view, position, { scroll: false });
    const uploads = await desk.photos.add(files);
    if (!uploads.length) return;
    const { selection, doc } = desk.editor.state;
    const { position: into, index } = findBlock(selection);
    const isInPictures = doc.child(index).type.name === "pictures";

    desk.putPhotos(
      uploads.map((upload) => ({ upload })),
      isInPictures ? { into } : {},
    );
  }

  function handleDrop(view, event, _slice, isMoved) {
    const files = [...(event.dataTransfer?.files ?? [])];
    if (isMoved || !files.length) return false;
    const place = view.posAtCoords({ left: event.clientX, top: event.clientY });

    event.preventDefault();
    desk.start();
    addFiles(files, place?.pos ?? null);
    return true;
  }

  const addPicture = (address) =>
    desk.photos.reserve({
      name: PASTED_PHOTO,
      open: () => toFile(address, `${PASTED_PHOTO}.png`),
    });

  const sayLeft = (left) =>
    desk.notice({
      key: "pictures",
      text: count(
        left,
        "A picture from another site was not copied. Its place is marked in the text.",
        "{n} pictures from another site were not copied. Their places are marked in the text.",
      ),
    });

  function takeDrops(page) {
    page.addEventListener("dragover", (event) => {
      if (event.dataTransfer.types.includes("Files")) event.preventDefault();
    });
    page.addEventListener("drop", (event) => {
      const files = [...event.dataTransfer.files];
      if (event.defaultPrevented || !files.length) return;
      event.preventDefault();
      addFiles(files);
    });
  }

  return {
    takeDrops,
    props: {
      handlePaste,
      handleDrop,
      transformPastedHTML: (html) =>
        cleanPastedHtml(html, { addPicture, onleft: sayLeft }),
    },
  };
}
