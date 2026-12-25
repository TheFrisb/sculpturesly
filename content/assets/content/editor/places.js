import { NodeSelection } from "@tiptap/pm/state";
import { flash, isCalm, isNarrow } from "./dom.js";
import { isDead, listLinks } from "./links.js";
import {
  focusPart,
  isPart,
  openPart,
  partElement,
  positionOf,
  putCursor,
  selectNode,
} from "./parts.js";
import { MARGIN } from "./viewport.js";

const DEAD_LINK = new Set(["dead_link", "link"]);
const IN_SETTINGS = new Set(["no_credit", "no_piece_named"]);
const IN_OPENING = new Set(["title", "standfirst", "piece", "photo"]);
const OF_PICTURE = new Set([
  "no_description",
  "weak_description",
  "no_origin",
  ...IN_SETTINGS,
]);

/** Moves the focus and the page to a place of the story. */
export function createPlaces(desk) {
  let lastFocus = null;
  let isByKeys = false;

  function select(position, { isInner = false } = {}) {
    const { view, state } = desk.editor;
    if (position > state.doc.content.size || !state.doc.nodeAt(position))
      return;
    desk.start();
    selectNode(view, position);
    if (isInner) return;
    const element = partElement(view, position);
    if (element) focusPart(element);
  }

  function focusStory() {
    const { view, state } = desk.editor;
    const { selection } = state;
    const isOnPart =
      selection instanceof NodeSelection && !selection.$from.depth;
    const element = isOnPart && partElement(view, selection.from);

    if (element) focusPart(element);
    else view.focus();
  }

  const canFocus = (element) =>
    element.isConnected &&
    element.checkVisibility({ visibilityProperty: true });

  function focusLast() {
    const isElsewhere = lastFocus && lastFocus !== desk.editor.view.dom;

    if (isElsewhere && canFocus(lastFocus))
      lastFocus.focus({ preventScroll: true });
    else if (desk.hasStarted) focusStory();
  }

  /** Gives the keyboard a place again when what had the focus is gone. */
  function keepFocus() {
    const { activeElement, body } = document;
    const open = [...document.querySelectorAll("dialog[open]")].at(-1);
    const isNowhere = activeElement === body;
    const last = isNowhere ? lastFocus : activeElement;

    if (!isByKeys) return;
    if (open && (isNowhere || !canFocus(activeElement)))
      open.querySelector("h2")?.focus();
    else if (!open && last && !canFocus(last)) focusStory();
  }

  function enterStory() {
    const { view, state } = desk.editor;

    if (isPart(state.doc.firstChild)) select(0);
    else putCursor(view, 1);
  }

  function focusField(control) {
    if (!control) return;
    control.focus({ preventScroll: true });
    (control.closest(".w-field, .w-main") ?? control).scrollIntoView({
      block: "center",
      behavior: "instant",
    });
  }

  function show({ field, block, item, code }) {
    const isInStory = field === "body" || IN_OPENING.has(field);

    if (isInStory) desk.closeSheet();
    desk.start();
    if (field === "body") return showInText(block, item, code);
    if (isInStory) return showOpening(field, code);
    if (isNarrow.matches) desk.openSheet();
    const { where, search, facts } = desk.shell.details.groups;
    if (field === "facts") return facts.list.focus(item ?? 0);
    return focusField(
      {
        topic: () => where.topic,
        question: () => where.question,
        truth: where.findTruth,
        slug: search.openAddress,
        search_title: search.openFields,
      }[field]?.(),
    );
  }

  function showOpening(field, code) {
    const { title, answer, controls } = desk.opening;
    const { change, add } = controls;

    if (OF_PICTURE.has(code)) return desk.openPhoto({ isOpening: true, code });
    if (field === "title") return focusField(title);
    if (field === "standfirst") return focusField(answer);
    return focusField(change.hidden ? add : change);
  }

  function showInText(block, item, code) {
    const { view, state } = desk.editor;
    const { doc } = state;
    if (block === null || block === undefined || block >= doc.childCount)
      return enterStory();
    const node = doc.child(block);
    const position = positionOf(doc, block);

    if (DEAD_LINK.has(code) && showDeadLink(position, node)) return undefined;
    if (node.type.name === "pictures" && Number.isInteger(item))
      return showPhoto(position, node, item, code);
    if (isPart(node)) select(position);
    const element = partElement(view, position);
    if (code === "empty_row")
      element.querySelector("[data-field=page]").focus();
    else if (isPart(node)) openPart(view, position);
    else putCursor(view, position + node.nodeSize - 1, { bias: -1 });
    if (element) flash(element);
    return undefined;
  }

  function showDeadLink(position, node) {
    const { view, state } = desk.editor;
    const link = listLinks(state.doc).find(
      ({ from, to, attrs }) =>
        from >= position &&
        to <= position + node.nodeSize &&
        isDead(desk, attrs),
    );

    if (link) putCursor(view, link.to, { bias: -1 });
    return Boolean(link);
  }

  function showPhoto(position, part, item, code) {
    const at = Math.min(item, part.childCount - 1);
    const place = position + 1 + positionOf(part, at);
    if (IN_SETTINGS.has(code)) return desk.openPhoto({ position: place, code });
    select(place, { isInner: true });
    const element = partElement(desk.editor.view, place);
    const control = {
      no_origin: ".w-origin select",
      no_photo: ".w-photo-note button",
    }[code];

    element
      .querySelector(control ?? "[data-field=alt] textarea")
      ?.focus({ preventScroll: true });
    element.scrollIntoView({ block: "center" });
    return undefined;
  }

  function showTravel({ before, after }) {
    const { view } = desk.editor;
    const start = before.content.findDiffStart(after.content);
    if (start === null) return showField(before.attrs, after.attrs);
    const { node } = view.domAtPos(Math.min(start, after.content.size));
    const element =
      node.nodeType === Node.TEXT_NODE ? node.parentElement : node;
    const { top, bottom } = element.getBoundingClientRect();

    if (element === view.dom) return;
    if (top < MARGIN.top || bottom > innerHeight - MARGIN.bottom)
      element.scrollIntoView({ block: "center", behavior: "instant" });
  }

  function showField(before, after) {
    const { title, answer } = desk.opening;
    const name = Object.keys(after).find(
      (key) => JSON.stringify(before[key]) !== JSON.stringify(after[key]),
    );

    focusField({ title, standfirst: answer }[name]);
  }

  document.addEventListener("focusin", ({ target }) => {
    if (target.closest("dialog, .w-notices")) return;
    lastFocus = target;
    if (desk.shell?.page.contains(target)) desk.start();
  });
  document.addEventListener("keydown", () => (isByKeys = true), true);
  document.addEventListener("pointerdown", () => (isByKeys = false), true);
  desk.events.on("travel", showTravel);

  function showFocus() {
    const { view } = desk.editor;
    const { activeElement } = document;

    if (activeElement === view.dom)
      view.dispatch(view.state.tr.scrollIntoView());
    else if (activeElement?.matches("input, textarea, select"))
      activeElement.scrollIntoView({ block: "nearest", behavior: "instant" });
  }

  return {
    select,
    focusStory,
    focusLast,
    keepFocus,
    enterStory,
    show,
    showFocus,
    scrollTo(element) {
      if (!(element instanceof HTMLElement)) return;
      element.scrollIntoView({
        block: "start",
        behavior: isCalm.matches ? "instant" : "smooth",
      });
    },
  };
}
