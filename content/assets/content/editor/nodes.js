import { Schema } from "@tiptap/pm/model";
import { LOCAL_FIELDS, schema as rules } from "./story.js";

const LINKED = /^(https?:|mailto:|tel:|\/(?!\/)|#)/i;
const LONGEST_ADDRESS = 500;
const HEADINGS = ["h1", "h2", "h3", "h4", "h5", "h6"];

const defaultsOf = (fields = {}) =>
  Object.fromEntries(
    Object.entries(fields).map(([name, rule]) => [
      name,
      { default: rule.default },
    ]),
  );

function readJson(text) {
  try {
    return JSON.parse(text || "{}");
  } catch {
    return false;
  }
}

function readAddress(element) {
  const address = element.getAttribute("href").trim();

  return LINKED.test(address) &&
    !/[\s\p{Cc}]/u.test(address) &&
    address.length <= LONGEST_ADDRESS &&
    URL.canParse(address, location.origin)
    ? { kind: "address", id: null, address }
    : false;
}

function node(name, extra) {
  const { group, content, marks = [], attrs } = rules.nodes[name];

  return {
    group,
    content,
    marks: marks.join(" "),
    attrs: defaultsOf(attrs),
    ...extra,
  };
}

function part(name, extra) {
  const hasContent = Boolean(rules.nodes[name].content);

  return node(name, {
    atom: !hasContent,
    defining: true,
    isolating: true,
    parseDOM: [
      {
        tag: `[data-block="${name}"]`,
        getAttrs: (element) => readJson(element.dataset.attrs),
      },
    ],
    toDOM: ({ attrs }) => {
      const values = {
        "data-block": name,
        "data-attrs": JSON.stringify(attrs),
      };
      return hasContent ? ["div", values, 0] : ["div", values];
    },
    ...extra,
  });
}

const caption = (name, tag, className, label) =>
  node(name, {
    defining: true,
    isolating: true,
    selectable: false,
    parseDOM: [{ tag: `[data-block="${name}"]` }],
    toDOM: () => [
      tag,
      {
        class: className,
        "data-block": name,
        "data-stop": "",
        "data-label": label,
        role: "group",
        "aria-label": label,
      },
      0,
    ],
  });

const cell = (name, tag, tableRole) =>
  node(name, {
    tableRole,
    isolating: true,
    parseDOM: [{ tag }],
    toDOM: () => [tag, { "data-stop": "" }, 0],
  });

const plain = (name, tag, extra) =>
  node(name, { parseDOM: [{ tag }], toDOM: () => [tag, 0], ...extra });

const isHead = (row) =>
  row.content.content.every((one) => one.type.name === "tableHeader");

/** Makes the schema of the text from content/schema.json. */
export const createSchema = () =>
  new Schema({
    topNode: "doc",
    nodes: {
      paragraph: plain("paragraph", "p"),
      doc: {
        content: rules.nodes.doc.content,
        attrs: defaultsOf({ ...rules.story, ...LOCAL_FIELDS }),
      },
      text: { group: "inline" },
      heading: node("heading", {
        defining: true,
        parseDOM: HEADINGS.map((tag, index) => ({
          tag,
          attrs: { level: index < 2 ? 2 : 3 },
        })),
        toDOM: ({ attrs }) => [`h${attrs.level}`, 0],
      }),
      bulletList: plain("bulletList", "ul"),
      orderedList: plain("orderedList", "ol"),
      listItem: plain("listItem", "li", { defining: true }),
      smallPrint: node("smallPrint", {
        defining: true,
        parseDOM: [{ tag: "p.j-small", priority: 60 }],
        toDOM: () => ["p", { class: "j-small" }, 0],
      }),
      comparison: part("comparison"),
      table: node("table", {
        tableRole: "table",
        isolating: true,
        selectable: false,
        parseDOM: [{ tag: "table" }],
        toDOM: () => ["table", { class: "j-table" }, 0],
      }),
      tableRow: node("tableRow", {
        tableRole: "row",
        selectable: false,
        parseDOM: [{ tag: "tr" }],
        toDOM: (row) => [isHead(row) ? "thead" : "tbody", ["tr", 0]],
      }),
      tableHeader: cell("tableHeader", "th", "header_cell"),
      tableCell: cell("tableCell", "td", "cell"),
      pictures: part("pictures"),
      photo: part("photo", {
        attrs: {
          ...defaultsOf(rules.nodes.photo.attrs),
          upload: { default: null },
        },
      }),
      photoTitle: caption(
        "photoTitle",
        "strong",
        "j-picture-title",
        "Title, if it needs one",
      ),
      photoLine: caption(
        "photoLine",
        "span",
        "j-picture-line",
        "Line under it",
      ),
      pieceRow: part("pieceRow"),
      gap: part("gap"),
    },
    marks: {
      link: {
        attrs: defaultsOf(rules.marks.link.attrs),
        inclusive: false,
        parseDOM: [
          {
            tag: "a[data-link]",
            getAttrs: (element) => readJson(element.dataset.link),
          },
          { tag: "a[href]", getAttrs: readAddress },
        ],
        toDOM: ({ attrs }) => [
          "a",
          {
            href: attrs.address || `#${attrs.kind}-${attrs.id}`,
            "data-link": JSON.stringify(attrs),
          },
          0,
        ],
      },
      bold: {
        parseDOM: [{ tag: "strong" }, { tag: "b" }],
        toDOM: () => ["strong", 0],
      },
      italic: {
        parseDOM: [{ tag: "em" }, { tag: "i" }],
        toDOM: () => ["em", 0],
      },
    },
  });
