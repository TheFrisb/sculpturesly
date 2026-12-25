import {
  choice,
  field,
  fill,
  h,
  put,
  select,
  setChoice,
  setOff,
  setValue,
  showError,
} from "./dom.js";
import { openDialog } from "./dialog.js";
import { isoDay } from "./dates.js";
import { drawCard, pick } from "./finder.js";
import { LICENCES, ORIGINS, photoName } from "./photo-facts.js";
import { cut } from "./story.js";
import { toolButton } from "./views/part.js";

const NARROW = 640;
const FORMS = [
  { name: "Wide", ratio: "16 / 9" },
  { name: "Upright", ratio: "4 / 5" },
  { name: "Square", ratio: "1" },
];
const TEXTS = [
  ["maker", "Maker", 200],
  ["title", "Title of the work", 300],
  ["year", "Year", 40],
  ["holder", "Museum or library", 200],
  ["address", "Address of its page", 500],
];
const ALT_HELP =
  "For people who cannot see the picture. Say what they would miss without it.";

/** Opens the settings of a photo: what stays in view, its words, its origin. */
export function openPhotoSettings(desk, target) {
  const { editor } = desk;
  const isOpening = Boolean(target.isOpening);
  const node = () =>
    isOpening ? null : editor.state.doc.nodeAt(target.position);
  const ids = () => {
    if (isOpening)
      return { photo: desk.get("photo"), upload: desk.get("photo_upload") };
    return node()?.attrs ?? {};
  };
  const card = () => desk.cards.get(`photo:${ids().photo}`);
  const source = () => card() ?? desk.photos.get(ids().upload);
  const nameNow = () =>
    isOpening
      ? card()?.title || source()?.name || "Main picture"
      : photoName(desk, node(), {
          at: editor.state.doc.resolve(target.position).index(),
        });
  const describe = (values, options) =>
    card() && desk.photos.describe(card().id, values, options);

  const ring = h("span", { class: "w-ring", "aria-hidden": "true" });
  const picture = h("img", { alt: "", draggable: "false" });
  const point = h("div", { class: "w-point" }, picture, ring);
  const crops = FORMS.map(({ name, ratio }) => {
    const image = h("img", { alt: "" });
    return {
      image,
      element: h(
        "figure",
        {},
        h("span", { class: "w-crop", style: `aspect-ratio: ${ratio}` }, image),
        h("figcaption", {}, name),
      ),
    };
  });
  const sliders = {
    focus_x: slider("From the left", "focus_x"),
    focus_y: slider("From the top", "focus_y"),
  };
  const turn = toolButton("Turn the photo", async () => {
    put(turn, "aria-busy", "true");
    setOff(turn, "The photo is being turned");
    await desk
      .attempt(() => desk.photos.turn(card().id))
      .then(() => desk.say(`${nameNow()} turned to the right`))
      .catch(() => {});
    put(turn, "aria-busy", null);
    setOff(turn, "");
    draw();
  });
  const alt = h("textarea", {
    maxlength: 300,
    oninput: () => {
      const value = cut(alt.value, 300);
      if (isOpening) desk.set("photo_alt", value, "the description");
      else {
        const { tr } = editor.state;
        tr.setNodeAttribute(target.position, "alt", value);
        desk.steps.group(tr, `alt@${target.position}`, "the description");
        editor.view.dispatch(tr);
      }
    },
  });
  const line = isOpening
    ? h("textarea", {
        maxlength: 300,
        oninput: () =>
          desk.set(
            "photo_line",
            cut(line.value, 300),
            "the line under the picture",
          ),
      })
    : null;
  const origins = choice("Where it comes from", ORIGINS, {
    onchange: (value) => describe({ origin: value }),
  });
  const inputs = Object.fromEntries(
    TEXTS.map(([name, , limit]) => [
      name,
      h("input", {
        type: name === "address" ? "url" : "text",
        maxlength: limit,
        oninput: () =>
          describe({ [name]: inputs[name].value }, { isTyped: true }),
      }),
    ]),
  );
  const licence = select(LICENCES, {
    onchange: (value) => describe({ licence: value }),
  });
  const readOn = h("input", {
    type: "date",
    max: isoDay(),
    onchange: () => describe({ licence_read_on: readOn.value || null }),
  });
  const changed = h("input", {
    type: "checkbox",
    onchange: () => describe({ is_changed: changed.checked }),
  });
  const museum = h(
    "div",
    { class: "w-fields" },
    TEXTS.map(([name, label]) => field(label, inputs[name], { name })),
    field("Licence", licence, { name: "licence" }),
    field("Licence read on", readOn, { name: "licence_read_on" }),
    h(
      "label",
      { class: "w-choice" },
      changed,
      h("span", {}, "We cut or changed it"),
    ),
  );
  const piece = h("div", { class: "w-row is-still" });
  const choosePiece = toolButton("Choose a piece", async () => {
    const chosen = await pick(desk, {
      title: "The piece in the picture",
      kinds: ["piece"],
      query: "",
    });
    if (!chosen) return;
    desk.cards.set(`piece:${chosen.id}`, chosen);
    describe({ product: chosen.id });
  });
  const pieceHolder = h(
    "div",
    { class: "w-field" },
    h("p", { class: "w-label" }, "The piece in the picture"),
    piece,
    choosePiece,
  );
  const layout = choice(
    "Place on the page",
    [
      { value: "wide", label: "Across the page" },
      { value: "beside", label: "Beside the text" },
    ],
    {
      onchange: (value) => {
        const { state, view } = editor;
        const $at = state.doc.resolve(target.position);
        const { tr } = state;
        tr.setNodeAttribute($at.before(1), "layout", value);
        view.dispatch(tr.setMeta("step", "the place of the pictures"));
        draw();
      },
    },
  );
  const notes = h("div", { class: "w-photo-notes" });
  const whatIsMissing = h("p", { class: "w-stops" });
  const waiting = h("p", { class: "w-hint" });
  const facts = h(
    "div",
    { class: "w-fields" },
    origins,
    whatIsMissing,
    museum,
    pieceHolder,
  );
  const focusTools = h(
    "section",
    { class: "w-fields" },
    h("p", { class: "w-label" }, "Press what must stay in view."),
    point,
    h(
      "div",
      { class: "w-sliders" },
      sliders.focus_x.element,
      sliders.focus_y.element,
    ),
    h(
      "div",
      { class: "w-crops" },
      crops.map(({ element }) => element),
    ),
    h("div", { class: "w-moves" }, turn),
  );

  function slider(label, name) {
    const control = h("input", {
      type: "range",
      min: 0,
      max: 100,
      step: 5,
      oninput: () =>
        describe({ [name]: Number(control.value) }, { isTyped: true }),
    });
    const value = h("output", {});
    return {
      control,
      value,
      element: h(
        "label",
        { class: "w-slider" },
        h("span", {}, label),
        control,
        value,
      ),
      set(number) {
        if (
          control !== document.activeElement ||
          Number(control.value) !== number
        )
          control.value = number;
        control.setAttribute("aria-valuetext", `${number} percent`);
        value.textContent = `${number}%`;
      },
    };
  }

  function press(event) {
    const box = picture.getBoundingClientRect();
    const share = (value, start, size) =>
      Math.round(Math.min(1, Math.max(0, (value - start) / size)) * 100);

    describe(
      {
        focus_x: share(event.clientX, box.left, box.width),
        focus_y: share(event.clientY, box.top, box.height),
      },
      { isTyped: true },
    );
  }
  point.addEventListener("pointerdown", (event) => {
    if (event.button) return;
    event.preventDefault();
    point.setPointerCapture(event.pointerId);
    press(event);
  });
  point.addEventListener("pointermove", (event) => {
    if (point.hasPointerCapture(event.pointerId)) press(event);
  });

  function countUses(id) {
    let uses =
      desk.get("opening") === "photo" && desk.get("photo") === id ? 1 : 0;
    editor.state.doc.descendants(({ type, attrs }) => {
      if (type.name === "photo" && attrs.photo === id) uses += 1;
    });
    return uses;
  }

  function drawNotes(known) {
    const lines = [];
    const elsewhere = desk.photoStories.get(known.id) ?? [];

    if (!isOpening && known.width < NARROW)
      lines.push(
        `${known.name} is ${known.width} px wide, so it stands beside the text. Across the page it needs 640 px.`,
      );
    if (countUses(known.id) > 1)
      lines.push("This photo is in this story twice.");
    for (const { id, title } of elsewhere)
      if (id !== desk.id)
        lines.push(
          `This photo is also in “${title || "Story without a title"}”.`,
        );
    fill(
      notes,
      lines.map((text) => h("p", { class: "w-hint" }, text)),
    );
  }

  function draw() {
    if (!isOpening && node()?.type.name !== "photo") return dialog.close();
    const known = card();
    const src = known?.image.src ?? source()?.preview ?? "";

    heading().textContent = nameNow();
    if (picture.getAttribute("src") !== src) picture.src = src;
    setValue(alt, isOpening ? desk.get("photo_alt") : node().attrs.alt);
    if (line) setValue(line, desk.get("photo_line"));
    facts.hidden = focusTools.hidden = !known;
    waiting.hidden = Boolean(known);
    waiting.textContent = source()?.words
      ? `${source().name}: ${source().words}`
      : "";
    if (!known) return undefined;
    const place = `${known.focus_x}% ${known.focus_y}%`;
    ring.style.left = `${known.focus_x}%`;
    ring.style.top = `${known.focus_y}%`;
    for (const { image } of crops) {
      if (image.getAttribute("src") !== src) image.src = src;
      image.style.objectPosition = place;
    }
    sliders.focus_x.set(known.focus_x);
    sliders.focus_y.set(known.focus_y);
    setChoice(origins, known.origin);
    museum.hidden = known.origin !== "museum";
    for (const [name] of TEXTS)
      if (inputs[name] !== document.activeElement)
        setValue(inputs[name], known[name]);
    licence.value = known.licence;
    if (readOn !== document.activeElement)
      readOn.value = known.licence_read_on ?? "";
    changed.checked = known.is_changed;
    pieceHolder.hidden = !["supplier", "scene"].includes(known.origin);
    const shown = desk.cards.get(`piece:${known.product}`);
    fill(piece, shown ? drawCard(shown) : known.product_name || "No piece yet");
    whatIsMissing.textContent = desk.photos.whatIsMissing(known);
    whatIsMissing.hidden = !whatIsMissing.textContent;
    drawNotes(known);
    if (!isOpening) {
      const part = editor.state.doc.resolve(target.position).node(1);
      const isSmall = part.childCount === 1 && known.width < NARROW;
      setChoice(layout, isSmall ? "beside" : part.attrs.layout);
      const wide = layout.querySelector("input");
      wide.disabled = isSmall;
    }
    return undefined;
  }

  const findMissing = () =>
    ({
      no_description: alt,
      weak_description: alt,
      no_origin: origins.querySelector("input"),
      no_credit: inputs.holder.value ? licence : inputs.holder,
      no_piece_named: choosePiece,
    })[target.code];

  const update = (detail) => {
    if (detail?.id && detail.id !== card()?.id) return;
    if (detail?.text) {
      const [name] = Object.keys(detail.values ?? {});
      const control = inputs[name] ?? (name === "licence" ? licence : alt);
      showError(control, detail.text);
    } else
      for (const control of [...Object.values(inputs), licence])
        showError(control, "");
    draw();
  };
  const stopping = new AbortController();
  const dialog = openDialog({
    title: nameNow(),
    name: "is-side",
    body: h(
      "div",
      { class: "w-fields w-photo-settings" },
      waiting,
      focusTools,
      field("What it shows", alt, { help: ALT_HELP, name: "alt" }),
      line ? field("Line under it", line, { name: "line" }) : null,
      facts,
      isOpening ? null : layout,
      notes,
    ),
    onclose() {
      stopping.abort();
      if (!isOpening) desk.select(target.position, { isInner: true });
      const back = isOpening
        ? document.querySelector("[data-opening-settings]")
        : editor.view.nodeDOM(target.position)?.querySelector?.(".j-shot");
      back?.focus({ preventScroll: true });
    },
  });
  const heading = () => dialog.querySelector("h2");

  desk.events.on("photo-card photos", update, stopping);
  draw();
  findMissing()?.focus();
  return dialog;
}
