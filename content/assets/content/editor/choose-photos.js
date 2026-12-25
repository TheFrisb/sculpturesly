import { button, count, device, fill, h, icon, isTouch, put } from "./dom.js";
import { openDialog } from "./dialog.js";
import { pick } from "./finder.js";
import { newPhoto } from "./photo-facts.js";
import { insertPart, partElement, removePart } from "./parts.js";
import { MOST_PHOTOS } from "./story.js";
import { toolButton } from "./views/part.js";

const TYPES =
  "image/jpeg,image/png,image/webp,image/avif,image/heic,image/heif";

/** Lets the writer choose photos and puts them where they were asked for. */
export function createPhotoChoice(desk) {
  function choose(target = {}) {
    const isOne = "replace" in target || target.opening;
    const holder = h("div", { class: "w-photo-choice" });
    let picked = null;
    const finish = (entries) => {
      picked = entries;
      dialog.close();
    };
    const send = (list) => {
      const files = [...list];
      finish({ files: isOne ? files.slice(0, 1) : files });
    };
    const dialog = openDialog({
      title: target.opening ? "Main picture" : "Pictures",
      name: "is-photos",
      body: holder,
      onclose() {
        desk.events.emit("photo-choice", null);
        document.removeEventListener("paste", pasteFiles, true);
        if (picked) place(picked, target);
        else desk.focusLast();
      },
    });

    function pasteFiles(event) {
      const found = event.clipboardData?.files;
      if (!found?.length) return;
      event.preventDefault();
      event.stopPropagation();
      send(found);
    }

    function choice(label, help, name, run) {
      const isOff = !desk.isOnline() && !["camera", "plus"].includes(name);
      const control = button("", run, { class: "w-menu-item" });
      fill(
        control,
        icon(name),
        h(
          "span",
          {},
          h("strong", {}, label),
          help ? h("small", {}, help) : null,
        ),
      );
      if (isOff) {
        put(control, "aria-disabled", "true");
        control.title = "Needs a connection";
      }
      return control;
    }

    function start() {
      const input = h("input", {
        type: "file",
        accept: isTouch.matches ? "image/*" : TYPES,
        multiple: !isOne,
        hidden: true,
        onchange: () => send(input.files),
      });
      const camera = h("input", {
        type: "file",
        accept: "image/*",
        capture: "environment",
        hidden: true,
        onchange: () => send(camera.files),
      });
      const drop = h(
        "div",
        { class: "w-drop-zone" },
        h(
          "strong",
          {},
          isOne
            ? "Drop your photo here, or paste it"
            : "Drop your photos here, or paste them",
        ),
        h(
          "p",
          {},
          isOne
            ? "One photo, as it comes from the phone or the camera."
            : "Several at once, as they come from the phone or the camera.",
        ),
        button("From this computer", () => input.click(), {
          class: "w-button is-main",
        }),
      );

      drop.addEventListener("dragover", (event) => {
        event.preventDefault();
        drop.classList.add("is-over");
      });
      drop.addEventListener("dragleave", () =>
        drop.classList.remove("is-over"),
      );
      drop.addEventListener("drop", (event) => {
        event.preventDefault();
        send(event.dataTransfer.files);
      });
      fill(
        holder,
        input,
        camera,
        isTouch.matches
          ? [
              choice("Take a photo", "Opens the camera", "camera", () =>
                camera.click(),
              ),
              choice(
                `Choose from this ${device}`,
                isOne ? "One photo" : "One or several",
                "plus",
                () => input.click(),
              ),
            ]
          : drop,
        choice("Used before", "From another story", "search", usedBefore),
        choice("Of a piece", "By name or SKU", "search", ofPiece),
        target.opening
          ? choice(
              "No main picture",
              "The story can stand without one.",
              "close",
              () => finish({ none: true }),
            )
          : null,
      );
      holder.querySelector("button")?.focus();
    }

    function usedBefore() {
      const grid = createGrid({
        isOne,
        onpick: (cards) => finish({ cards }),
        empty: "No photo yet. Photos from your other stories will be here.",
        async load(page) {
          const { photos, next } = await desk.server.get(desk.urls.photos, {
            page,
          });
          return { photos, next };
        },
      });
      show("Used before", grid);
    }

    async function ofPiece() {
      const card = await pick(desk, {
        title: "Of a piece",
        kinds: ["piece"],
      });
      if (!card) return;
      if (target.opening) return finish({ piece: card });
      const grid = createGrid({
        isOne,
        onpick: (images) => finish({ images }),
        empty: `${card.name} has no photo.`,
        async load() {
          const { photos } = await desk.server.get(desk.urls.photos, {
            piece: card.id,
          });
          return { photos, next: null };
        },
      });
      show(card.name, grid);
    }

    function show(name, grid) {
      const back = toolButton("Back", start);
      fill(
        holder,
        h("div", { class: "w-step" }, back, h("h3", {}, name), grid.add),
        grid.element,
      );
      back.focus();
      grid.ready.then((first) => {
        if (document.activeElement === back) first?.focus();
      });
    }

    document.addEventListener("paste", pasteFiles, true);
    start();
    return dialog;
  }

  async function place(picked, target) {
    if (picked.none) return desk.opening.put({ opening: "words" });
    if (picked.piece)
      return desk.opening.put({ opening: "piece", piece: picked.piece });
    let entries = picked.cards?.map((card) => ({ card })) ?? [];

    if (picked.files)
      entries = (await desk.photos.add(picked.files)).map((upload) => ({
        upload,
      }));
    if (picked.images) {
      const cards = [];
      for (const image of picked.images) {
        const card = await desk.attempt(() =>
          desk.photos.takeOfPiece(image.product_image),
        );
        if (card) cards.push({ card });
      }
      entries = cards;
    }
    for (const { card } of entries)
      if (card) desk.cards.set(`photo:${card.id}`, card);
    if (entries.length) putPhotos(entries, target, { isChosen: true });
    return undefined;
  }

  function putPhotos(entries, target = {}, { isChosen = false } = {}) {
    const { editor } = desk;
    const { state, view } = editor;

    if (target.opening)
      return desk.opening.put({ opening: "photo", ...entries[0] });
    if ("replace" in target) {
      const [{ card, upload }] = entries;
      const node = state.doc.nodeAt(target.replace);
      const { tr } = state;
      tr.setNodeAttribute(target.replace, "photo", card?.id ?? null);
      tr.setNodeAttribute(target.replace, "upload", upload?.id ?? null);
      if (card?.alt && !node.attrs.alt)
        tr.setNodeAttribute(target.replace, "alt", card.alt);
      view.dispatch(tr.setMeta("step", "the change of the photo"));
      return focusPhoto(target.replace);
    }
    const photos = entries.map(newPhoto);
    let first = null;

    if ("into" in target) {
      const node = state.doc.nodeAt(target.into);
      const room = Math.max(0, MOST_PHOTOS - node.childCount);
      const inside = photos.splice(0, room);
      if (inside.length) {
        const { tr, schema } = state;
        const end = target.into + node.nodeSize - 1;
        tr.insert(
          end,
          inside.map((photo) => schema.nodeFromJSON(photo)),
        );
        view.dispatch(tr.setMeta("step", "the new photos"));
        first = end;
      }
    }
    const chunks = [];
    while (photos.length) chunks.push(photos.splice(0, MOST_PHOTOS));
    let after = "into" in target ? { ...beside(state, target.into) } : null;

    if ("instead" in target) {
      after = beside(state, target.instead);
      after.isGap = true;
    }
    for (const chunk of chunks) {
      const position = insertPart(
        view,
        { type: "pictures", attrs: { layout: "wide" }, content: chunk },
        after,
      );
      first ??= position + 1;
      after = beside(editor.state, position);
    }
    if ("instead" in target) {
      removePart(view, target.instead);
      if (first !== null) first -= 1;
    }
    if (isChosen && first !== null) focusPhoto(first);
    if (!isChosen)
      desk.say(count(entries.length, "1 photo added", "{n} photos added"));
    return undefined;
  }

  function focusPhoto(position) {
    requestAnimationFrame(() => {
      const element = partElement(desk.editor.view, position);
      const control = element?.querySelector("[data-field=alt] textarea");
      if (!control) return;
      desk.start();
      desk.select(position, { isInner: true });
      control.focus({ preventScroll: true });
      control.scrollIntoView({ block: "center" });
    });
  }

  return { choosePhotos: choose, putPhotos };
}

const beside = (state, position) => ({
  position,
  index: state.doc.resolve(position).index(0),
});

function createGrid({ isOne, onpick, empty, load }) {
  const chosen = new Map();
  const list = h("ul", { class: "w-photo-grid", role: "list" });
  const note = h("p", { class: "w-none" }, "Looking for the photos");
  const add = button("", () => onpick([...chosen.values()]), {
    class: "w-button is-main",
    hidden: true,
  });
  const more = toolButton("Show more", () => next(), { hidden: true });
  let page = 1;
  let isWaiting = false;

  function pressed(photo, control) {
    if (isOne) return onpick([photo]);
    const key = photo.id ?? photo.product_image;
    if (chosen.has(key)) chosen.delete(key);
    else chosen.set(key, photo);
    put(control, "aria-pressed", String(chosen.has(key)));
    add.hidden = !chosen.size;
    add.textContent = count(chosen.size, "Add 1 photo", "Add {n} photos");
    return undefined;
  }

  async function next() {
    if (isWaiting) return;
    isWaiting = true;
    try {
      const { photos, next: following } = await load(page);
      const first = list.childElementCount;
      list.append(
        ...photos.map((photo) => {
          const label =
            photo.alt ||
            photo.title ||
            photo.name ||
            "Photo without a description";
          const control = h(
            "button",
            {
              type: "button",
              class: "w-thumb",
              title: label,
              "aria-pressed": isOne ? null : "false",
              onclick: () => pressed(photo, control),
            },
            h("img", { src: photo.image.src, alt: label, loading: "lazy" }),
          );
          return h("li", {}, control);
        }),
      );
      page = following ?? 0;
      more.hidden = !following;
      note.hidden = list.childElementCount > 0;
      note.textContent = empty;
      if (first) list.children[first]?.querySelector("button").focus();
    } catch (error) {
      note.hidden = false;
      note.textContent =
        {
          offline: "Needs a connection",
          signed_out: "You are signed out",
        }[error.kind] ?? "The shop does not answer. Try again.";
    }
    isWaiting = false;
  }

  return {
    add,
    ready: next().then(() => list.querySelector("button")),
    element: h(
      "div",
      { class: "w-grid-holder" },
      note,
      list,
      h("div", { class: "w-moves" }, more),
    ),
  };
}
