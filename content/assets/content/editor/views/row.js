import { button, count, fill, h, icon, select, setOff, sign } from "../dom.js";
import { drawCard, pick } from "../finder.js";
import { isPicked } from "../rows.js";
import { createArea, createHead, createPart, toolButton } from "./part.js";

const COUNTS = [3, 4, 6, 8];
const MOST_PIECES = 8;
const REMOVE = "remove";
const LIMITS = { height: 1000, price: 1000000 };

/** Shows a row of pieces with the rule or the hand that chose them. */
export function pieceRow(desk) {
  return (props) => {
    const { getPos, editor } = props;
    const kept = new Set();
    let part = null;
    let lastTotal = null;
    const change = (values, step = "the row of pieces") => {
      const { tr } = editor.state;
      const position = getPos();
      for (const [name, value] of Object.entries(values))
        tr.setNodeAttribute(position, name, value);
      editor.view.dispatch(tr.setMeta("step", step));
      desk.rows.refresh();
    };
    const heading = createArea(() => part, "Heading", "heading", {
      limit: 120,
      step: "the heading of the row",
      className: "w-row-heading",
      wrap: h("h3", { class: "j-row-name", role: "none" }),
    });
    const line = createArea(() => part, "Why these pieces", "line", {
      limit: 300,
      step: "the line under the heading",
      className: "w-row-line",
      wrap: h("p", { class: "j-row-line" }),
    });
    const page = button("", choosePage, {
      class: "w-button is-value",
      "data-field": "page",
    });
    const material = select(
      [
        { value: "", label: "Any" },
        ...desk.materials.map(({ id, name }) => ({ value: id, label: name })),
      ],
      { onchange: (value) => change({ material: Number(value) || null }) },
    );
    const height = createNumber(() => part, "height");
    const price = createNumber(() => part, "price");
    const number = select(
      COUNTS.map((value) => ({ value, label: String(value) })),
      { onchange: (value) => change({ count: Number(value) }) },
    );
    const rule = h(
      "div",
      { class: "w-rule" },
      label("Page in the shop", page),
      label("Material", material),
      label("Height up to, cm", height.control),
      label("Price up to, EUR", price.control),
      label("Number of pieces", number),
    );
    const picks = h("ul", { class: "w-picks", role: "list" });
    let drawnPicks = "";
    const add = toolButton("Add a piece", async () => {
      const card = await pick(desk, { title: "Add a piece", kinds: ["piece"] });
      if (!card) return;
      const { ids } = part.node.attrs;
      if (ids.includes(card.id))
        return desk.say(`${card.name} stands in this row already`);
      change({ ids: [...ids, card.id] });
      return undefined;
    });
    const picker = h("div", { class: "w-picker" }, picks, add);
    const swap = toolButton("", () => {
      const { attrs } = part.node;
      if (isPicked(attrs)) change({ ids: [] });
      else {
        const { cards } = desk.rows.get(getPos());
        change({
          ids: cards.slice(0, MOST_PIECES).map(({ id }) => id),
        });
      }
    });
    const found = h("p", { class: "w-hint" });
    const soldOut = h("div", { class: "w-sold" });
    const fields = h(
      "div",
      { class: "w-row-fields w-tool", contenteditable: "false" },
      rule,
      picker,
      h("div", { class: "w-moves" }, swap),
      soldOut,
      found,
    );
    const shelf = h("ul", { class: "j-pieces" });
    const more = h("span", { class: "j-go" });
    const shown = h(
      "div",
      { class: "w-row-shown", contenteditable: "false" },
      shelf,
      more,
    );
    const head = createHead(desk, props);
    const dom = h(
      "section",
      { class: "j-row" },
      head.dom,
      heading.wrapper,
      line.wrapper,
      fields,
      shown,
    );

    async function choosePage() {
      const card = await pick(desk, {
        title: "Choose a page",
        kinds: ["page"],
      });
      if (card) change({ page: card.kind, page_id: card.id });
    }

    const findPage = (attrs, answer) =>
      answer.page ?? desk.cards.get(`${attrs.page}:${attrs.page_id}`);

    function drawHeading(node, answer) {
      const from = findPage(node.attrs, answer);

      heading.draw(
        node,
        from && !isPicked(node.attrs) ? `From ${from.name}` : "",
      );
    }

    function drawRule(attrs, answer) {
      const card = findPage(attrs, answer);
      const isByHand = isPicked(attrs);

      fill(page, card?.name || "Choose a page", icon("chevron"));
      material.value = attrs.material ?? "";
      height.draw(attrs.height);
      price.draw(attrs.price);
      number.value = attrs.count;
      for (const field of rule.children)
        if (field !== rule.firstChild) field.hidden = isByHand;
      picker.hidden = !isByHand;
      swap.textContent = isByHand ? "Choose by a rule" : "Pick them myself";
      setOff(
        add,
        attrs.ids.length >= MOST_PIECES && "Eight pieces are the most",
      );
      setOff(swap, !isByHand && !answer.cards.length && "Choose a page first");
    }

    function drawPicks({ ids }) {
      const cards = ids.map((id) => desk.cards.get(`piece:${id}`));
      const key = JSON.stringify([ids, cards, [...kept]]);
      if (key === drawnPicks) return;

      drawnPicks = key;
      const giveBack = holdFocus();
      const move = (index, step) => () => {
        const next = [...ids];
        const [id] = next.splice(index, 1);
        next.splice(index + step, 0, id);
        change({ ids: next });
      };

      fill(
        picks,
        ids.map((id, index) => {
          const card = cards[index];
          const name = card?.name || "Piece";
          const up = sign("up", `Move ${name} up`, move(index, -1), {
            "data-press": "up",
          });
          const down = sign("down", `Move ${name} down`, move(index, 1), {
            "data-press": "down",
          });
          setOff(up, index === 0 && `${name} is already first`);
          setOff(down, index === ids.length - 1 && `${name} is already last`);
          return h(
            "li",
            { "data-piece": id },
            card ? drawCard(card) : name,
            h(
              "span",
              { class: "w-moves" },
              up,
              down,
              sign(
                "close",
                `Remove ${name}`,
                () => change({ ids: ids.filter((other) => other !== id) }),
                { "data-press": REMOVE },
              ),
            ),
          );
        }),
      );
      fill(
        soldOut,
        cards
          .filter(
            (card) =>
              card &&
              ["sold_out", "gone"].includes(card.state) &&
              !kept.has(card.id),
          )
          .map((card) =>
            h(
              "div",
              { class: "w-note" },
              h(
                "p",
                {},
                card.state === "sold_out"
                  ? `${card.name} is sold out.`
                  : `${card.name || "A piece"} is no longer in the shop.`,
              ),
              h(
                "span",
                { class: "w-moves" },
                toolButton("Put a similar piece in its place", () =>
                  replacePiece(card),
                ),
                card.state === "sold_out"
                  ? toolButton("Keep it, marked as sold out", () => {
                      kept.add(card.id);
                      desk.redraw();
                    })
                  : null,
              ),
            ),
          ),
      );
      soldOut.hidden = !soldOut.childElementCount;
      giveBack();
    }

    /** Remembers the button that has the focus, for the same one after a redraw. */
    function holdFocus() {
      const { activeElement } = document;
      const held = picks.contains(activeElement)
        ? activeElement.closest("[data-piece]")
        : null;
      if (!held) return () => {};
      const { piece } = held.dataset;
      const { press } = activeElement.dataset;
      const place = [...picks.children].indexOf(held);

      return () => {
        const rows = [...picks.children];
        const same = rows.find((row) => row.dataset.piece === piece);
        const row = same ?? rows[Math.min(place, rows.length - 1)];
        const button = row?.querySelector(
          `[data-press="${same ? press : REMOVE}"]`,
        );
        (button ?? add).focus({ preventScroll: true });
      };
    }

    async function replacePiece(old) {
      const card = await pick(desk, {
        title: "Put a similar piece in its place",
        kinds: ["piece"],
        query: old.name,
      });
      if (!card) return;
      const { ids } = part.node.attrs;
      change({ ids: ids.map((id) => (id === old.id ? card.id : id)) });
    }

    function drawShelf(answer) {
      const { cards, total, page: from } = answer;
      const inRow = [3, 5, 6].includes(cards.length)
        ? 3
        : Math.min(4, cards.length);

      shelf.dataset.inRow = inRow;
      shelf.style.setProperty("--in-row", inRow || 1);
      const drawn = cards.map((card) =>
        JSON.stringify([card.id, card.state, card.price, card.cutout?.small]),
      );
      if (shelf.dataset.drawn !== drawn.join()) {
        shelf.dataset.drawn = drawn.join();
        fill(shelf, cards.map(drawPiece));
      }
      shelf.hidden = !cards.length;
      more.hidden = !from?.count;
      fill(
        more,
        from ? `${from.name}: all ${from.count} in stock` : "",
        icon("right"),
      );
      found.textContent = describeFound(answer);
      found.hidden = !found.textContent;
      if (
        part?.isCurrent &&
        answer.state === "ready" &&
        lastTotal !== null &&
        lastTotal !== total
      )
        desk.say(
          count(total, "One piece in stock fits", "{n} pieces in stock fit"),
        );
      if (answer.state === "ready") lastTotal = total;
    }

    const describeFound = (answer) => {
      const { state, total, text } = answer;
      if (isPicked(part.node.attrs)) return "";
      if (state === "empty")
        return "Choose a page, or pick the pieces yourself.";
      if (state === "failed") return text;
      if (state === "loading")
        return desk.isOnline()
          ? "Looking for the pieces"
          : "Needs a connection";
      if (!total)
        return "No piece in stock fits. Change the height, the price or the page.";
      return count(
        total,
        "One piece in stock fits.",
        "{n} pieces in stock fit. These show now:",
      );
    };

    function label(text, control) {
      return h(
        "label",
        { class: "w-small-field" },
        h("span", { class: "w-label" }, text),
        control,
      );
    }

    return createPart(desk, props, {
      dom,
      head,
      draw(node, current) {
        part = current;
        let position = 0;
        try {
          position = getPos();
        } catch {
          position = 0;
        }
        const answer = desk.rows.get(position);

        drawHeading(node, answer);
        line.draw(node);
        drawRule(node.attrs, answer);
        drawPicks(node.attrs);
        drawShelf(answer);
        dom.classList.toggle("is-loading", answer.state === "loading");
      },
    });
  };
}

function drawPiece(card) {
  const { cutout } = card;
  const isGone = card.state === "gone";
  const photo = cutout
    ? h(
        "span",
        { class: "j-up" },
        h("img", {
          src: cutout.small,
          width: cutout.image.width,
          height: cutout.image.height,
          alt: "",
          draggable: "false",
        }),
      )
    : card.image
      ? h(
          "span",
          { class: "j-piece-photo" },
          h("img", { src: card.image.src, alt: "", draggable: "false" }),
        )
      : null;

  return h(
    "li",
    {
      class: `j-piece ${cutout ? "is-piece" : ""}`,
      style: cutout
        ? `--a: ${cutout.aspect}; --img: url("${cutout.outline}")`
        : null,
    },
    h(
      "span",
      { class: "j-piece-link" },
      h("span", { class: "j-body" }, photo),
      h(
        "span",
        { class: "j-piece-words" },
        h("span", { class: "j-piece-name" }, card.name || "A piece"),
        h(
          "span",
          { class: "j-piece-facts" },
          isGone ? "No longer for sale" : card.facts,
        ),
        isGone
          ? null
          : h(
              "span",
              { class: "j-piece-price" },
              card.state === "sold_out" ? "Sold out" : card.price,
            ),
      ),
    ),
  );
}

/** Reads the whole number in typed words, such as 1500 in "1,500" and 99 in "99.50". */
function readNumber(text) {
  const digits = text
    .replace(/\s/g, "")
    .replace(/[.,]\d{0,2}$/, "")
    .replace(/\D/g, "");

  return Number(digits) || null;
}

function createNumber(part, name) {
  const read = () => {
    const number = readNumber(control.value);
    return number && Math.min(number, LIMITS[name]);
  };
  const control = h("input", {
    type: "text",
    inputmode: "decimal",
    placeholder: "Any",
    autocomplete: "off",
    maxlength: 12,
    oninput: () => part().set(name, read(), "the row of pieces"),
    onchange: () => {
      control.value = read() ?? "";
    },
  });

  return {
    control,
    draw(value) {
      if (control === document.activeElement) return;
      control.value = value ?? "";
    },
  };
}
