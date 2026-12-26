import { choice, field, h, setChoice, setValue, write } from "./dom.js";
import { cut, firstSentence, schema } from "./story.js";
import { toolButton } from "./views/part.js";

const LONG_TITLE = 45;
const SHORT_TITLE = 29;
const LONGEST_FIRST = 120;
const SLENDER = 0.35;
const CUTS = [
  { value: "usual", label: "In front of the colour of {topic}" },
  { value: "open", label: "Cut out, with its gaps open" },
  { value: "pale", label: "Cut out as a pale piece" },
  { value: "photo", label: "The photo as it is" },
];

/** Draws the top of the story: the title, the answer and the main picture. */
export function createOpening(desk) {
  const cutouts = new Map();
  const title = createText("title", "Title", {
    hint: "In the words people type",
    step: "the title",
    className: "w-title-field",
  });
  const answer = createText("standfirst", "Answer", {
    hint: "Two or three sentences. The first names the thing and answers.",
    step: "the answer",
    className: "w-answer-field",
    help: "The first sentence is also shown in every list and in the shop, without the rest.",
  });
  const firstLength = h("p", { class: "w-help", hidden: true });
  const stand = h("div", { class: "w-stand" });
  const change = toolButton("Change", () =>
    desk.choosePhotos({ opening: true }),
  );
  const add = toolButton("Add a photo", () =>
    desk.choosePhotos({ opening: true }),
  );
  const settings = toolButton(
    "Settings",
    () => desk.openPhoto({ isOpening: true }),
    { "data-opening-settings": "" },
  );
  const cuts = choice("How it stands", CUTS, {
    onchange: (value) => {
      desk.set("cut", value, "the way the piece stands");
      loadCutout();
    },
  });
  const words = h("p", { class: "w-main-words" });
  const state = h("p", { class: "w-hint", hidden: true });
  const stops = h("p", { class: "w-stops", hidden: true });
  const main = h(
    "section",
    { class: "w-main w-tool", "aria-label": "Main picture" },
    h(
      "div",
      { class: "w-main-head" },
      h("span", { class: "w-name" }, "Main picture"),
      h("span", { class: "w-moves" }, settings, change, add),
    ),
    words,
    cuts,
    state,
    stops,
  );
  const shown = h("div", { class: "j-shown j-wrap" });
  const wall = h(
    "header",
    { class: "j-hall j-wall j-opening" },
    h(
      "div",
      { class: "j-open j-wrap" },
      h("div", { class: "j-say" }, title.element, answer.element, firstLength),
      stand,
    ),
  );
  const element = h("div", { class: "w-opening" }, wall, shown, main);

  function createText(name, label, { hint, step, className, help }) {
    const limit = schema.story[name].max;
    const control = h("textarea", {
      class: "w-line",
      placeholder: hint,
      maxlength: limit,
      enterkeyhint: "next",
      oninput: () => {
        const text = control.value.replace(/\s*\n+\s*/g, " ");
        if (text !== control.value) setValue(control, text);
        desk.set(name, cut(text, limit), step);
      },
      onkeydown: (event) => {
        if (event.key !== "Enter" || event.isComposing) return;
        event.preventDefault();
        if (name === "title") answer.control.focus();
        else desk.enterStory();
      },
    });
    const wrap =
      name === "title"
        ? h("h1", { role: "none" })
        : h("p", { class: "j-answer" });
    const holder = field(label, control, { help, name, wrap });

    holder.classList.add(className);
    return { control, element: holder };
  }

  function put({ opening, piece, card, upload }) {
    const { state, view } = desk.editor;
    const { tr } = state;

    if (piece) desk.cards.set(`piece:${piece.id}`, piece);
    if (card) desk.cards.set(`photo:${card.id}`, card);
    tr.setDocAttribute("opening", opening);
    if (piece) tr.setDocAttribute("piece", piece.id);
    if (opening === "photo") {
      tr.setDocAttribute("photo", card?.id ?? null);
      tr.setDocAttribute("photo_upload", upload?.id ?? null);
      if (card?.alt && !desk.get("photo_alt"))
        tr.setDocAttribute("photo_alt", card.alt);
    }
    view.dispatch(tr.setMeta("step", "the main picture"));
    loadCutout();
  }

  async function loadCutout() {
    const piece = desk.get("piece");
    const way = desk.get("cut");
    if (desk.get("opening") !== "piece" || !piece || way === "photo") return;
    const key = `${piece}:${way}`;
    if (readCutout() || !desk.isOnline()) return draw();
    cutouts.set(key, { isWaiting: true });
    draw();
    try {
      const { cutout } = await desk.server.post(desk.urls.cutout, {
        piece,
        cut: way,
      });
      cutouts.set(key, { cutout });
    } catch {
      cutouts.delete(key);
    }
    draw();
  }

  /** Returns what is known of the cut-out. A rough one is none on a wall. */
  function readCutout() {
    const piece = desk.get("piece");
    const way = desk.get("cut");
    const known = desk.cards.get(`piece:${piece}`)?.cutout;
    const found =
      cutouts.get(`${piece}:${way}`) ??
      (way === "usual" && known ? { cutout: known } : undefined);

    return found?.cutout?.is_rough ? { cutout: null } : found;
  }

  function drawPiece(card, found) {
    const { cutout } = found ?? {};

    if (cutout && desk.get("cut") !== "photo") {
      wall.style.setProperty("--a", cutout.aspect);
      wall.style.setProperty("--img", `url("${cutout.outline}")`);
      wall.classList.toggle("is-slender", cutout.top_share <= SLENDER);
      return [
        "piece",
        h(
          "div",
          { class: "j-body is-piece" },
          h(
            "span",
            { class: "j-up" },
            h("img", {
              src: cutout.image.src,
              width: cutout.image.width,
              height: cutout.image.height,
              alt: card.name,
              draggable: "false",
            }),
          ),
        ),
      ];
    }
    if (!card?.image) return ["words", null];
    wall.style.setProperty("--a", card.image.width / card.image.height);
    return [
      "print",
      h(
        "div",
        { class: "j-body is-photo" },
        h(
          "span",
          { class: "j-up" },
          h(
            "span",
            { class: "j-print" },
            h("img", {
              src: card.image.src,
              width: card.image.width,
              height: card.image.height,
              alt: card.name,
              draggable: "false",
            }),
          ),
        ),
      ),
    ];
  }

  function drawPhoto() {
    const card = desk.cards.get(`photo:${desk.get("photo")}`);
    const sent = desk.photos.get(desk.get("photo_upload"));
    const known = card ?? sent;

    if (!known) return ["words", null];
    wall.style.setProperty("--a", known.width / known.height);
    return [
      "photo",
      h(
        "div",
        { class: "j-photo" },
        h("img", {
          src: card?.image.src ?? sent.preview,
          alt: desk.get("photo_alt"),
          draggable: "false",
          style: card
            ? `object-position: ${card.focus_x}% ${card.focus_y}%`
            : null,
        }),
        card?.mark ? h("span", { class: "j-mark" }, card.mark) : null,
        sent ? h("p", { class: "w-progress" }, sent.words) : null,
      ),
    ];
  }

  let drawn = "";

  function draw() {
    const opening = desk.get("opening");
    const piece = desk.cards.get(`piece:${desk.get("piece")}`);
    const photo = desk.cards.get(`photo:${desk.get("photo")}`);
    const found = readCutout();
    const sent = desk.photos.get(desk.get("photo_upload"));
    const key = JSON.stringify([
      opening,
      desk.get("piece"),
      desk.get("cut"),
      desk.get("photo"),
      piece,
      photo,
      found,
      sent && [sent.state, sent.words],
      opening === "photo" && [desk.get("photo_line"), desk.get("photo_alt")],
    ]);

    if (key !== drawn) {
      drawn = key;
      wall.classList.remove("is-slender");
      wall.style.removeProperty("--img");
      const [kind, picture] =
        opening === "piece" && desk.get("piece")
          ? drawPiece(piece, found)
          : opening === "photo"
            ? drawPhoto()
            : ["words", null];
      for (const name of ["piece", "print", "photo", "words"])
        wall.classList.toggle(`has-${name}`, name === kind);
      stand.replaceChildren(...(picture ? [picture] : []));
      stand.hidden = !picture;
      shown.classList.toggle("is-under-photo", kind === "photo");
      shown.replaceChildren(...describe(opening, piece, photo));
      shown.hidden = !shown.childElementCount;
    }
    drawTexts();
    drawTools({ opening, piece, photo, found, sent });
  }

  function describe(opening, piece, photo) {
    if (opening === "piece" && piece) {
      const isSold = piece.state === "sold_out";
      return [
        h(
          "p",
          { class: "is-piece-line" },
          h("b", {}, piece.name || "A piece"),
          h(
            "span",
            {},
            piece.state === "gone"
              ? "No longer for sale"
              : piece.state === "in_stock"
                ? `${piece.facts},`
                : piece.facts,
          ),
          piece.state === "in_stock" ? h("b", {}, piece.price) : null,
          isSold ? h("b", { class: "is-sold" }, "Sold out") : null,
        ),
      ];
    }
    const line = desk.get("photo_line");
    if (opening === "photo" && photo && (line || photo.credit))
      return [
        h(
          "p",
          { class: "is-piece-line is-caption" },
          line,
          photo.credit ? h("span", {}, photo.credit) : null,
        ),
      ];
    return [];
  }

  function drawTexts() {
    const text = desk.get("title");
    const { length } = text.trim();
    const first = firstSentence(desk.get("standfirst"));

    setValue(title.control, text);
    setValue(answer.control, desk.get("standfirst"));
    wall.classList.toggle("is-long", length > LONG_TITLE);
    wall.classList.toggle("is-short", length > 0 && length < SHORT_TITLE);
    wall.style.setProperty("--word", measureWord(text || "Title"));
    firstLength.hidden = first.length <= LONGEST_FIRST;
    write(
      firstLength,
      `The first sentence has ${first.length} letters. Keep it under ${LONGEST_FIRST}.`,
    );
  }

  function drawTools({ opening, piece, photo, found, sent }) {
    const topic = desk.topic?.name ?? "the story";
    const hasPiece = opening === "piece" && Boolean(piece);
    const hasPhoto = opening === "photo" && Boolean(photo || sent);

    change.hidden = !(hasPiece || hasPhoto);
    add.hidden = !change.hidden;
    settings.hidden = !hasPhoto;
    cuts.hidden = !hasPiece;
    setChoice(cuts, desk.get("cut"));
    write(cuts.querySelector("span"), CUTS[0].label.replace("{topic}", topic));
    write(
      words,
      hasPiece
        ? "The line under the picture comes from the piece."
        : hasPhoto
          ? ""
          : "No main picture. The story can stand without one.",
    );
    words.hidden = !words.textContent;
    const failed = hasPiece && found && !found.isWaiting && !found.cutout;
    write(
      state,
      !hasPiece
        ? ""
        : found?.isWaiting
          ? "The piece is still being cut out."
          : failed && desk.get("cut") !== "photo"
            ? "The piece could not be cut out. The photo is shown as it is."
            : "",
    );
    state.hidden = !state.textContent;
    const missing = !hasPhoto
      ? ""
      : !desk.get("photo_alt").trim()
        ? "Write what the picture shows. Without it the story cannot be published."
        : photo
          ? desk.photos.whatIsMissing(photo)
          : "";
    write(stops, missing);
    stops.hidden = !missing;
  }

  return {
    element,
    title: title.control,
    answer: answer.control,
    controls: { change, add },
    draw,
    loadCutout,
    put,
    readCutout,
  };
}

const canvas = document.createElement("canvas").getContext("2d");
const widths = new Map();

function measureWord(text) {
  if (!widths.has(text)) {
    canvas.font = '800 100px "Alegreya", serif';
    const words = text.replaceAll("-", "- ").split(/\s+/);
    const widest = Math.max(
      ...words.map(
        (word) => canvas.measureText(word).width / 100 - word.length * 0.012,
      ),
    );
    if (document.fonts.check('800 100px "Alegreya"')) widths.set(text, widest);
    return Math.max(widest, 0.5).toFixed(3);
  }
  return Math.max(widths.get(text), 0.5).toFixed(3);
}
