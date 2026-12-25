import { button, h, icon, put, select, setOff, sign } from "./dom.js";
import {
  canChangeKind,
  changeMark,
  currentPart,
  findList,
  isMarked,
  keyOf,
  kindOf,
  KINDS,
  setKind,
  toggleList,
} from "./commands.js";
import { openMenu } from "./menu.js";
import { moveCurrent } from "./move.js";
import { findPhoto, nameOf, removePart, removePhoto } from "./parts.js";

/** Draws the tools over the text. */
export function createTools(desk) {
  const kind = select([...KINDS, { value: "", label: "Part" }], {
    class: "w-kind",
    "aria-label": "Kind of text",
    onchange: (value) => value && setKind(desk, value),
  });
  const tools = {
    bold: tool("bold", "Bold", keyOf("B"), () => changeMark(desk, "bold")),
    italic: tool("italic", "Italic", keyOf("I"), () =>
      changeMark(desk, "italic"),
    ),
    link: tool("link", "Link", keyOf("K"), () => desk.editLink()),
    dots: tool("dots", "Dots", "", () => toggleList(desk, "bulletList")),
    numbers: tool("numbers", "Numbers", "", () =>
      toggleList(desk, "orderedList"),
    ),
  };
  const add = button("Add a part", () => desk.openAdd({ anchor: add }), {
    class: "w-button is-small",
    title: "Add a part (/)",
  });
  const keys = button("Keys", () => desk.showKeys(), {
    class: "w-button is-small is-plain",
    title: `Keys (${keyOf("/")})`,
  });
  const element = h(
    "div",
    {
      class: "w-toolbar",
      role: "toolbar",
      "aria-label": "Tools",
      "aria-controls": "story-text",
    },
    kind,
    tools.bold,
    tools.italic,
    tools.link,
    tools.dots,
    tools.numbers,
    add,
    h("span", { class: "w-spring" }),
    keys,
  );

  add.prepend(icon("plus"));
  keepFocus(element);
  rove(element);
  return {
    element,
    draw: () => drawTools(desk, tools, kind),
  };
}

/** Draws the few tools at the foot of a narrow screen. */
export function createDock(desk) {
  const undo = tool("undo", "Undo", "", () => desk.undo());
  const tools = {
    bold: tool("bold", "Bold", "", () => changeMark(desk, "bold")),
    link: tool("link", "Link", "", () => desk.editLink()),
  };
  const more = tool("more", "More", "", openMore);
  const details = button("Details", () => desk.openSheet(), {
    class: "w-button is-small",
  });
  const element = h(
    "div",
    {
      class: "w-dock",
      role: "toolbar",
      "aria-label": "Tools",
      "aria-controls": "story-text",
      "data-area": "",
    },
    sign("plus", "Add a part", () => desk.openAdd()),
    sign("camera", "Add a photo", () => desk.choosePhotos({})),
    tools.link,
    tools.bold,
    undo,
    more,
    details,
  );

  function openMore() {
    const { state } = desk.editor;
    const { index, position, node } = currentPart(state);
    const photo = findPhoto(state);
    const name = photo ? "photo" : nameOf(node);
    const canKind = canChangeKind(state);
    const list = findList(state)?.node.type.name;

    openMenu({
      title: "More",
      items: [
        {
          label: "Italic",
          icon: "italic",
          isOn: isMarked(state, state.schema.marks.italic),
          run: () => changeMark(desk, "italic"),
          off: canKind ? "" : "Only for text",
        },
        ...KINDS.map(({ value, label }) => ({
          label,
          icon: kindOf(state) === value ? "check" : null,
          isOn: kindOf(state) === value,
          run: () => setKind(desk, value),
          off: canKind ? "" : "Only for text",
        })),
        {
          label: "List with dots",
          icon: "dots",
          isOn: list === "bulletList",
          run: () => toggleList(desk, "bulletList"),
          off: canKind ? "" : "Only for text",
        },
        {
          label: "List with numbers",
          icon: "numbers",
          isOn: list === "orderedList",
          run: () => toggleList(desk, "orderedList"),
          off: canKind ? "" : "Only for text",
        },
        {
          label: `Move ${name} up`,
          icon: "up",
          run: () => moveCurrent(desk, -1),
        },
        {
          label: `Move ${name} down`,
          icon: "down",
          run: () => moveCurrent(desk, 1),
        },
        {
          label: `Remove ${name}`,
          icon: "close",
          run: () =>
            photo
              ? removePhoto(desk.editor.view, photo.position, { isKey: true })
              : removePart(desk.editor.view, position, { isKey: true }),
          off: index === null ? "Nothing to remove" : "",
        },
      ],
      onclose: () => desk.editor.view.focus(),
    });
  }

  keepFocus(element);
  rove(element);
  return {
    element,
    draw() {
      drawTools(desk, tools, null);
      setOff(undo, desk.steps.canUndo() ? "" : "Nothing to undo");
    },
  };
}

function tool(name, label, keys, run) {
  const control = sign(name, label, run, { class: "w-tool-button" });

  control.dataset.title = keys ? `${label} (${keys})` : label;
  control.title = control.dataset.title;
  return control;
}

function drawTools(desk, tools, kind) {
  const { state } = desk.editor;
  const { marks } = state.schema;
  const list = findList(state)?.node.type.name;
  const canKind = canChangeKind(state);
  const kindNow = kindOf(state);
  const inHeading = kindNow.startsWith("heading") ? "Not in a heading" : "";
  const { node, $from } = state.selection;
  const allows = (mark) =>
    !node && $from.parent.type.allowsMarkType(marks[mark]);

  if (kind) {
    kind.lastChild.hidden = canKind;
    kind.disabled = !canKind;
    kind.value = canKind ? kindNow || "paragraph" : "";
  }
  for (const [name, control] of Object.entries(tools)) {
    const isList = name === "dots" || name === "numbers";
    const isOn = isList
      ? list === (name === "dots" ? "bulletList" : "orderedList")
      : isMarked(state, marks[name]);
    const reason = isList
      ? canKind
        ? ""
        : "Only for text"
      : allows(name)
        ? ""
        : inHeading || "Only for text";
    put(control, "aria-pressed", String(isOn));
    control.classList.toggle("is-on", isOn);
    setOff(control, reason);
  }
}

function keepFocus(element) {
  element.addEventListener("pointerdown", (event) => {
    if (event.target.closest("button")) event.preventDefault();
  });
}

function rove(element) {
  const list = () =>
    [...element.querySelectorAll("button, select")].filter(
      (control) => !control.hidden,
    );
  const choose = (control) => {
    for (const other of list()) other.tabIndex = other === control ? 0 : -1;
  };

  queueMicrotask(() => choose(list()[0]));
  element.addEventListener("focusin", ({ target }) => choose(target));
  element.addEventListener("keydown", (event) => {
    if (event.target.matches("select") && /Arrow(Up|Down)/.test(event.key))
      return;
    const controls = list();
    const at = controls.indexOf(event.target);
    const next = {
      ArrowRight: controls[at + 1],
      ArrowLeft: controls[at - 1],
      Home: controls[0],
      End: controls.at(-1),
    }[event.key];
    if (!next) return;
    event.preventDefault();
    next.focus();
  });
}
