import { closeHistory } from "@tiptap/pm/history";
import { NodeSelection, TextSelection } from "@tiptap/pm/state";
import { firstWords, h } from "./dom.js";
import { findBlock, findPhoto, nameOf, positionOf } from "./parts.js";

const EDGE = 110;

const isSection = (node) => node?.type.name === "heading";

/** Lists the headings of a text with their places. */
export function listSections(doc) {
  const sections = [];

  doc.forEach((node, position, index) => {
    if (!isSection(node)) return;
    sections.push({
      position,
      index,
      level: node.attrs.level,
      name: node.textContent.trim(),
    });
  });
  return sections;
}

function sectionRange(doc, index) {
  const { level } = doc.child(index).attrs;
  let end = index + 1;

  while (
    end < doc.childCount &&
    !(isSection(doc.child(end)) && doc.child(end).attrs.level <= level)
  )
    end += 1;
  return { from: index, to: end, level };
}

function findNeighbour(doc, { from, to, level }, step) {
  if (step > 0)
    return to < doc.childCount && doc.child(to).attrs.level === level
      ? sectionRange(doc, to)
      : null;
  for (let index = from - 1; index >= 0; index -= 1) {
    const node = doc.child(index);
    if (!isSection(node) || node.attrs.level > level) continue;
    return node.attrs.level === level ? sectionRange(doc, index) : null;
  }
  return null;
}

export const canMoveSection = (doc, index, step) =>
  findNeighbour(doc, sectionRange(doc, index), step) !== null;

function moveRange(view, from, to, place) {
  const { doc, selection, tr } = view.state;
  const content = doc.slice(from, to).content;
  const target = place > from ? place - (to - from) : place;
  const isInside = selection.from >= from && selection.to <= to;

  tr.delete(from, to).insert(target, content);
  if (isInside) {
    const shift = target - from;
    tr.setSelection(
      selection instanceof NodeSelection
        ? NodeSelection.create(tr.doc, selection.from + shift)
        : TextSelection.create(
            tr.doc,
            selection.anchor + shift,
            selection.head + shift,
          ),
    );
  }
  tr.setMeta("step", "the move");
  view.dispatch(closeHistory(tr));
  return target;
}

/** Moves a section, with all that belongs to it, past the next one. */
export function moveSection(desk, index, step) {
  const { view } = desk.editor;
  const { doc } = view.state;
  const range = sectionRange(doc, index);
  const neighbour = findNeighbour(doc, range, step);
  const name = nameOf(doc.child(index));

  if (!neighbour) {
    desk.say(`${name} is already ${step < 0 ? "first" : "last"}`);
    return null;
  }
  const target = moveRange(
    view,
    positionOf(doc, range.from),
    positionOf(doc, range.to),
    positionOf(doc, step < 0 ? neighbour.from : neighbour.to),
  );
  const now = view.state.doc.resolve(target).index(0);
  const peers = listSections(view.state.doc).filter(
    ({ level }) => level === range.level,
  );
  const place = peers.findIndex((section) => section.index === now) + 1;

  desk.say(`${name} is now ${place} of ${peers.length}`);
  return now;
}

/** Moves a block, or a photo inside its part, by one place. */
export function movePart(desk, position, step) {
  const { view } = desk.editor;
  const { doc } = view.state;
  const $at = doc.resolve(position);
  const { parent } = $at;
  const index = $at.index();
  const node = parent.child(index);
  const count = isPhoto(node) ? parent.childCount : lastWritten(doc);
  const name = isPhoto(node) ? `Photo ${index + 1}` : nameOf(node);
  const target = index + step;

  if (target < 0 || target >= count) {
    desk.say(`${name} is already ${step < 0 ? "first" : "last"}`);
    return null;
  }
  const neighbour = parent.child(target);
  const place = moveRange(
    view,
    position,
    position + node.nodeSize,
    step < 0
      ? position - neighbour.nodeSize
      : position + node.nodeSize + neighbour.nodeSize,
  );

  if (isPhoto(node)) desk.say(`${name} is now ${target + 1} of ${count}`);
  else sayPlace(desk, place, name);
  return place;
}

function moveTo(desk, from, index) {
  const { view } = desk.editor;
  const { doc } = view.state;
  const node = doc.nodeAt(from);
  const place = positionOf(doc, index);

  if (place === from || place === from + node.nodeSize) return;
  sayPlace(
    desk,
    moveRange(view, from, from + node.nodeSize, place),
    nameOf(node),
  );
}

function sayPlace(desk, position, name) {
  const { doc } = desk.editor.state;
  const index = doc.resolve(position).index(0);
  const before = index ? doc.child(index - 1) : null;

  desk.say(
    before
      ? `${name} is now after ${firstWords(before.textContent || nameOf(before))}`
      : `${name} is now first`,
  );
}

/** Moves what the cursor stands in by one place. */
export function moveCurrent(desk, step) {
  const { state } = desk.editor;
  const photo = findPhoto(state);
  const { position, index } = findBlock(state.selection);

  if (photo && state.doc.child(index).childCount > 1)
    return movePart(desk, photo.position, step);
  if (isSection(state.doc.child(index))) return moveSection(desk, index, step);
  return movePart(desk, position, step);
}

/** Runs a change and keeps an element where it stands on the screen. */
export function keepInPlace(element, run) {
  const top = element.getBoundingClientRect().top;

  run();
  if (element.isConnected)
    window.scrollBy({
      top: element.getBoundingClientRect().top - top,
      behavior: "instant",
    });
}

const isPhoto = (node) => node.type.name === "photo";

function lastWritten(doc) {
  const { lastChild, childCount } = doc;

  return childCount > 1 &&
    lastChild.type.name === "paragraph" &&
    !lastChild.content.size
    ? childCount - 1
    : childCount;
}

/** Moves a block with the pointer, with a line where it will land. */
export function createDrag(desk, { grip, surface, readPosition }) {
  const line = h("div", { class: "w-drop", hidden: true });
  let drag = null;

  surface.append(line);

  function placeFor(y) {
    const blocks = [...desk.editor.view.dom.children].slice(
      0,
      lastWritten(desk.editor.state.doc),
    );
    const index = blocks.findIndex((block) => {
      const box = block.getBoundingClientRect();
      return y < box.top + box.height / 2;
    });

    return index < 0 ? blocks.length : index;
  }

  function follow() {
    if (!drag?.isMoved) return;
    const blocks = desk.editor.view.dom.children;

    if (drag.y < EDGE) scrollBy(0, (drag.y - EDGE) / 6);
    if (drag.y > innerHeight - EDGE)
      scrollBy(0, (drag.y - innerHeight + EDGE) / 6);
    drag.index = placeFor(drag.y);
    const top = blocks[drag.index]?.getBoundingClientRect().top;
    const bottom = blocks[drag.index - 1]?.getBoundingClientRect().bottom;
    const edge = Math.max(
      ((top ?? bottom) + (bottom ?? top)) / 2,
      bottom ?? top,
    );
    line.hidden = false;
    line.style.top = `${edge - surface.getBoundingClientRect().top}px`;
    requestAnimationFrame(follow);
  }

  function stop(isDropped) {
    if (!drag) return;
    const { isMoved, index, from } = drag;

    drag = null;
    line.hidden = true;
    surface.classList.remove("is-dragging");
    if (isMoved && isDropped) moveTo(desk, from, index);
  }

  grip.addEventListener("pointerdown", (event) => {
    if (event.button) return;
    event.preventDefault();
    grip.setPointerCapture(event.pointerId);
    drag = {
      start: event.clientY,
      y: event.clientY,
      index: 0,
      from: readPosition(),
    };
  });
  grip.addEventListener("pointermove", (event) => {
    if (!drag) return;
    drag.y = event.clientY;
    if (drag.isMoved || Math.abs(drag.y - drag.start) < 6) return;
    drag.isMoved = true;
    surface.classList.add("is-dragging");
    requestAnimationFrame(follow);
  });
  grip.addEventListener("pointerup", () => stop(true));
  grip.addEventListener("pointercancel", () => stop(false));
  document.addEventListener("keydown", (event) => {
    if (event.key === "Escape") stop(false);
  });
  return { isDragging: () => Boolean(drag?.isMoved) };
}
