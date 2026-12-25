import schema from "../../../schema.json";

export { schema };

export const LOCAL_FIELDS = { photo_upload: { default: null } };
export const MOST_PHOTOS = 6;

const FIELDS = Object.keys(schema.story);
const HALF_LETTERS =
  /[\0]|[\ud800-\udbff](?![\udc00-\udfff])|(?<![\ud800-\udbff])[\udc00-\udfff]/g;

const SENTENCE_BREAK = /(?<=[.!?…])[”’"']?\s+(?=["“‘'(]?[A-Z0-9])/g;
const listShort = (words) => {
  const names = words.map((word) => word.replaceAll(".", "\\."));

  return new RegExp(`(?:^|[\\s(“‘"'])(?:${names.join("|")})\\.$`);
};
const SHORT_NAME = listShort(schema.abbreviations.before_name);
const SHORT_COUNT = listShort(schema.abbreviations.before_number);
const INITIAL = listShort(["[A-Z]"]);

const cleanText = (text) => text.replace(HALF_LETTERS, "");

/** Cleans a text and cuts it to the length that a field holds. */
export function cut(text, limit) {
  const letters = [...cleanText(text)];

  return letters.length <= limit
    ? letters.join("")
    : letters.slice(0, limit).join("");
}

/** Puts a story into the shape that the editor opens. */
export function toDocument(data) {
  const { body, ...fields } = data;

  return { type: "doc", attrs: fields, content: body.content };
}

/** Remembers what was made of a node, which never changes itself. */
export function remember(make) {
  const known = new WeakMap();

  return (node) => {
    if (!known.has(node)) known.set(node, make(node));
    return known.get(node);
  };
}

const readBlock = remember((node) => cleanNode(node.toJSON()));
const writeBlock = remember((node) => JSON.stringify(readBlock(node)));

function listBlocks({ content }) {
  const blocks = [...content.content];

  while (blocks.length > 1 && isEmptyLine(readBlock(blocks.at(-1))))
    blocks.pop();
  return blocks;
}

const readFields = ({ attrs }) =>
  Object.fromEntries(FIELDS.map((name) => [name, attrs[name]]));

export const readStory = (doc) => ({
  ...readFields(doc),
  body: { type: "doc", content: listBlocks(doc).map(readBlock) },
});

/** Writes a story as JSON at every letter; only the changed block is read again. */
export function writeStory(doc) {
  const fields = JSON.stringify(readFields(doc)).slice(0, -1);
  const blocks = listBlocks(doc).map(writeBlock).join(",");

  return `${fields},"body":{"type":"doc","content":[${blocks}]}}`;
}

export const sameStory = (one, other) =>
  JSON.stringify(sorted(one)) === JSON.stringify(sorted(other));

/** Returns the words of a block. */
export function readWords(node) {
  if (node.type === "text") return node.text;
  return (node.content ?? []).map(readWords).join("");
}

/** Reads a story the way the editor would write it, for comparing two. */
export function normalizeStory(schemaOfEditor, data) {
  return readStory(schemaOfEditor.nodeFromJSON(toDocument(data)));
}

/** Returns the first sentence, cut as the pages cut it. */
export function firstSentence(text) {
  const words = text.trim().split(/\s+/).join(" ");

  for (const { 0: gap, index } of words.matchAll(SENTENCE_BREAK)) {
    const before = words.slice(0, index);
    const end = index + gap.length;
    const isCount = /\d/.test(words[end]) && SHORT_COUNT.test(before);

    if (!isCount && !INITIAL.test(before) && !SHORT_NAME.test(before))
      return words.slice(0, end).trim();
  }
  return words;
}

function cleanNode(node) {
  if (node.type === "text") {
    const text = cleanText(node.text);
    if (!text) return null;
    const marks = node.marks?.map(cleanMark);
    return marks?.length
      ? { type: "text", text, marks }
      : { type: "text", text };
  }
  const rules = schema.nodes[node.type].attrs;
  const copy = { type: node.type };

  if (rules) copy.attrs = pick(node.attrs, rules);
  if (node.content) {
    const content = node.content.map(cleanNode).filter(Boolean);
    if (content.length) copy.content = content;
  }
  return copy;
}

function cleanMark(mark) {
  const rules = schema.marks[mark.type].attrs;

  return rules
    ? { type: mark.type, attrs: pick(mark.attrs, rules) }
    : { type: mark.type };
}

function pick(values = {}, rules) {
  return Object.fromEntries(
    Object.entries(rules).map(([name, rule]) => {
      const value = values[name] === undefined ? rule.default : values[name];
      return [name, typeof value === "string" ? cleanText(value) : value];
    }),
  );
}

function sorted(value) {
  if (Array.isArray(value)) return value.map(sorted);
  if (value === null || typeof value !== "object") return value;
  return Object.fromEntries(
    Object.keys(value)
      .sort()
      .map((name) => [name, sorted(value[name])]),
  );
}

const isEmptyLine = (node) => node.type === "paragraph" && !node.content;
