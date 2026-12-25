import { TextSelection } from "@tiptap/pm/state";
import { fill, h, isNarrow } from "./dom.js";
import { openDialog } from "./dialog.js";
import { createResults, createSearchBox, drawCard } from "./finder.js";
import { cardKey, findLink, isDead, linkAttributes } from "./links.js";
import { insertPart, showWhole } from "./parts.js";
import { toolButton } from "./views/part.js";

const KINDS = ["page", "piece", "story", "address"];
const MARK = /(^|[\s(“"‘'–—])@$/;
const LONGEST_QUERY = 60;

/** Links words: by "@" while writing, by the chosen words, and on a link that is there. */
export function createLinks(desk) {
  const canLink = (state) => {
    const { $from, $to } = state.selection;
    const { link } = state.schema.marks;

    return (
      $from.parent.inlineContent &&
      $from.parent.type.allowsMarkType(link) &&
      $to.parent.type.allowsMarkType(link)
    );
  };

  function keep(card) {
    if (card.id) desk.cards.set(cardKey(card), card);
    desk.touch();
  }

  function sayLinked(card, wasThere) {
    const isPage = card.kind === "category" || card.kind === "collection";

    desk.say(
      `Linked: ${card.name}${isPage && !wasThere ? ". Added to Pages in the shop" : ""}`,
    );
  }

  const hasPage = (card) =>
    desk.review.pages.some(
      ({ kind, id }) => kind === card.kind && id === card.id,
    );

  function put(card, { from, to, words }) {
    const { view } = desk.editor;
    const { state } = view;
    const { tr, schema } = state;
    const mark = schema.marks.link.create(linkAttributes(card));
    const wasThere = hasPage(card);

    keep(card);
    if (words) {
      tr.removeMark(from, to, schema.marks.link).addMark(from, to, mark);
      tr.setSelection(TextSelection.create(tr.doc, to));
    } else {
      const marks = state.storedMarks ?? state.doc.resolve(from).marks();
      const text = card.kind === "address" ? card.address : card.name;
      tr.replaceWith(
        from,
        to,
        schema.text(text, [
          mark,
          ...marks.filter(({ type }) => type !== mark.type),
        ]),
      );
      tr.setSelection(TextSelection.create(tr.doc, from + text.length));
    }
    tr.removeStoredMark(mark.type);
    view.dispatch(tr.setMeta("step", "the link").scrollIntoView());
    sayLinked(card, wasThere);
    view.focus();
  }

  function show(card, range) {
    const { view } = desk.editor;

    keep(card);
    if (range && range.to > range.from)
      view.dispatch(view.state.tr.delete(range.from, range.to));
    const isPiece = card.kind === "piece";
    const position = insertPart(view, {
      type: "pieceRow",
      attrs: isPiece
        ? { ids: [card.id] }
        : { page: card.kind, page_id: card.id },
    });
    desk.focusStory();
    showWhole(view, position);
    desk.say(
      `${isPiece ? card.name : `Pieces from ${card.name}`}, with picture and price, stands in the text.`,
    );
  }

  const canShow = (card) =>
    ["piece", "category", "collection"].includes(card?.kind);

  function remove({ from, to }) {
    const { view } = desk.editor;
    const { tr, schema } = view.state;

    tr.removeMark(from, to, schema.marks.link);
    view.dispatch(tr.setMeta("step", "taking the link out"));
    view.focus();
  }

  function edit() {
    const { state } = desk.editor;

    if (desk.isOffline()) return desk.explainOffline();
    if (!canLink(state)) {
      desk.say("Words in a heading cannot be a link.");
      return undefined;
    }
    const link = findLink(state);
    const { from, to } = link ?? state.selection;
    const words = state.doc.textBetween(from, to, " ");
    const target = link && desk.cards.get(cardKey(link.attrs));
    const foot = createFoot({
      onshow: () => {
        finish(null);
        show(results.card, null);
      },
    });
    const results = createResults(desk, {
      kinds: KINDS,
      onpick: (card) => finish(card),
      onchange: ({ id, card }) => {
        if (id) box.input.setAttribute("aria-activedescendant", id);
        else box.input.removeAttribute("aria-activedescendant");
        foot.update(canShow(card) ? card : null);
      },
    });
    const box = createSearchBox(results, {
      label: "Find a page, a piece or a story",
      value: link ? "" : words.slice(0, LONGEST_QUERY),
    });
    const current = link
      ? h(
          "div",
          { class: "w-current-link" },
          h(
            "div",
            { class: "w-row is-still" },
            target && !isDead(desk, link.attrs)
              ? drawCard(target)
              : h("strong", {}, describeTarget(desk, link)),
          ),
          toolButton("Take the link out", () => {
            finish(null);
            remove(link);
          }),
        )
      : null;
    let chosen = null;
    const finish = (card) => {
      chosen = card;
      dialog.close();
    };
    const dialog = openDialog({
      title: "Link",
      name: "is-finder",
      body: [current, box.element, results.element],
      foot: foot.element,
      focus: box.input,
      onclose() {
        results.stop();
        if (chosen) put(chosen, { from, to, words });
        else desk.editor.view.focus();
      },
    });

    box.input.select();
    if (box.input.value) results.search(box.input.value);
    return undefined;
  }

  return {
    canLink,
    edit,
    put,
    bubble: createBubble(desk, { edit, remove }),
    mention: createMention(desk, { put, show, canShow, canLink }),
  };
}

function createFoot({ onshow }) {
  const button = toolButton("Show it with picture and price", onshow, {
    hidden: true,
  });

  return {
    button,
    element: [
      h(
        "span",
        { class: "w-hint w-by-key", "aria-hidden": "true" },
        "Enter adds the link",
      ),
      button,
    ],
    update(card) {
      button.hidden = !card;
      if (card)
        button.setAttribute(
          "aria-label",
          `Show it with picture and price: ${card.name}, ${card.line}`,
        );
    },
  };
}

function describeTarget(desk, { attrs, words }) {
  if (attrs.kind === "address")
    return attrs.address || "This link leads nowhere.";
  const card = desk.cards.get(cardKey(attrs));

  if (!isDead(desk, attrs)) return card.name;
  if (attrs.kind === "story") return "This story is not there any more.";
  return `${card?.name || words} is no longer in the shop.`;
}

function createBubble(desk, { edit, remove }) {
  const words = h("div", { class: "w-bubble-words" });
  const element = h(
    "div",
    { class: "w-bubble", hidden: true, role: "group", "aria-label": "Link" },
    words,
    h(
      "span",
      { class: "w-moves" },
      toolButton("Choose another", () => edit()),
      toolButton("Take the link out", () => {
        const link = findLink(desk.editor.state);
        if (link) remove(link);
      }),
    ),
  );
  element.addEventListener("pointerdown", (event) => event.preventDefault());

  return {
    element,
    update() {
      const { state, view } = desk.editor;
      const link =
        state.selection.empty && desk.hasStarted && view.hasFocus()
          ? findLink(state)
          : null;

      if (element.contains(document.activeElement)) return;
      element.hidden = !link || desk.links.mention.isOpen();
      if (element.hidden) return;
      const card = desk.cards.get(cardKey(link.attrs));
      const dead = isDead(desk, link.attrs);
      element.classList.toggle("is-stop", dead);
      fill(
        words,
        h("strong", {}, describeTarget(desk, link)),
        !dead && card ? h("small", {}, card.line) : null,
      );
      const { surface } = desk;
      const box = surface.getBoundingClientRect();
      const start = view.coordsAtPos(link.from);
      const end = view.coordsAtPos(link.to);
      const left = Math.max(
        8,
        Math.min(start.left - box.left, box.width - element.offsetWidth - 8),
      );
      element.style.top = `${end.bottom - box.top + 6}px`;
      element.style.left = `${isNarrow.matches && box.width < 480 ? 8 : left}px`;
    },
  };
}

function createMention(desk, { put, show, canShow, canLink }) {
  let from = null;
  let query = "";
  const foot = createFoot({ onshow: () => showChosen() });
  const results = createResults(desk, {
    kinds: ["page", "piece", "story"],
    isReachable: true,
    onpick: (card) => choose(card),
    onchange({ id, card }) {
      const { dom } = desk.editor.view;
      if (id && from !== null) dom.setAttribute("aria-activedescendant", id);
      else dom.removeAttribute("aria-activedescendant");
      foot.update(canShow(card) ? card : null);
      if (from !== null) lay();
    },
  });
  const element = h(
    "section",
    { class: "w-mention", hidden: true, "aria-label": "Link" },
    results.element,
    h("div", { class: "w-dialog-foot" }, foot.element),
  );

  const range = () => ({
    from,
    to: desk.editor.state.selection.head,
    words: "",
  });

  function close() {
    if (from === null) return;
    from = null;
    query = "";
    results.stop();
    element.hidden = true;
    const { dom } = desk.editor.view;
    for (const name of ["activedescendant", "controls", "autocomplete"])
      dom.removeAttribute(`aria-${name}`);
  }

  function choose(card) {
    const place = range();
    close();
    put(card, place);
  }

  function showChosen() {
    const { card } = results;
    const place = range();
    close();
    if (card) show(card, place);
  }

  function lay() {
    const at = desk.editor.view.coordsAtPos(from);
    if (isNarrow.matches) {
      element.style.removeProperty("top");
      element.style.removeProperty("left");
      const covered = at.bottom + 8 - element.getBoundingClientRect().top;
      if (!element.hidden && covered > 0)
        window.scrollBy({ top: covered, behavior: "instant" });
      return;
    }
    const height = element.offsetHeight;
    const room = innerHeight - at.bottom - 12;

    element.style.left = `${Math.max(12, Math.min(at.left, innerWidth - element.offsetWidth - 12))}px`;
    element.style.top =
      room >= height || room >= at.top
        ? `${at.bottom + 6}px`
        : `${at.top - height - 6}px`;
  }

  function update(transaction) {
    const { state, view } = desk.editor;
    const { selection } = state;

    if (from !== null && transaction.docChanged)
      from = transaction.mapping.map(from, -1);
    if (from === null) {
      if (!transaction.docChanged || !selection.empty || !view.hasFocus())
        return;
      const { $from } = selection;
      if (!$from.parent.inlineContent || !canLink(state) || desk.isOffline())
        return;
      const before = $from.parent.textBetween(
        0,
        $from.parentOffset,
        "\n",
        "\n",
      );
      if (!MARK.test(before) || transaction.getMeta("history$")) return;
      from = selection.from - 1;
      query = null;
    }
    const isInside =
      selection.empty &&
      selection.from > from &&
      from <= state.doc.content.size &&
      selection.$from.sameParent(state.doc.resolve(from));
    const text = isInside
      ? state.doc.textBetween(from, selection.from, "\n", "\n")
      : "";
    if (!text.startsWith("@") || text.length > LONGEST_QUERY) return close();
    const words = text.slice(1);
    if (/^\s/.test(words) || /\s{2}$/.test(words)) return close();
    if (words === query) return lay();
    query = words;
    element.hidden = !words.trim();
    view.dom.setAttribute("aria-controls", results.listId);
    view.dom.setAttribute("aria-autocomplete", "list");
    results.later(words);
    lay();
  }

  function press(event) {
    if (from === null || element.hidden) return false;
    const step = { ArrowDown: 1, ArrowUp: -1 }[event.key];

    if (step) results.move(step);
    else if (event.key === "Enter" && !results.isEmpty) results.pick();
    else if (event.key === "Tab" && !event.shiftKey && !foot.button.hidden)
      foot.button.focus();
    else if (event.key === "Escape") close();
    else return false;
    event.preventDefault();
    event.stopPropagation();
    return true;
  }

  element.addEventListener("keydown", (event) => {
    if (event.key !== "Escape" && !(event.key === "Tab" && event.shiftKey))
      return;
    event.preventDefault();
    event.stopPropagation();
    if (event.key === "Escape") close();
    desk.editor.view.focus();
  });
  element.addEventListener("pointerdown", (event) => event.preventDefault());

  return {
    element,
    update,
    press,
    close,
    lay: () => from !== null && lay(),
    isOpen: () => from !== null && !element.hidden,
  };
}
