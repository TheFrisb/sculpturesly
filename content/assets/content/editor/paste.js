import { cut } from "./story.js";

const TAG = /<[a-z][^>]*>/gi;
const NUMBERED = /^\s*\(?([0-9]{1,3}|[a-z]{1,5})[.)]/i;
const HEADINGS = "h1, h2, h3, h4, h5, h6";
const NOT_COPIED = "A picture from another site was not copied.";
const LONGEST_ALT = 250;
const SMALLEST_SHOWN = 3;
const DATA_PICTURE = /^data:image\/(png|jpe?g|webp|gif|avif);base64,/i;

const styleOf = (element) => element.dataset.style ?? "";

function unwrap(element) {
  element.replaceWith(...element.childNodes);
}

function wrapContent(element, tag) {
  const wrapper = element.ownerDocument.createElement(tag);

  wrapper.append(...element.childNodes);
  element.append(wrapper);
}

function readMarks(root) {
  for (const element of root.querySelectorAll("[data-style]")) {
    const style = styleOf(element);
    const weight = style.match(/(?:^|;)\s*font-weight:\s*(\w+)/i)?.[1] ?? "";

    if (element.matches("b, strong")) {
      if (/^(normal|[1-5]00)$/i.test(weight)) unwrap(element);
    } else if (element.matches("span") && !element.closest(HEADINGS)) {
      if (/^(bold|bolder|[6-9]00)$/i.test(weight))
        wrapContent(element, "strong");
      if (/font-style:\s*italic/i.test(style)) wrapContent(element, "em");
    }
  }
}

function readWordItem(paragraph) {
  const style = styleOf(paragraph);
  if (!/mso-list:\s*l\d/i.test(style)) return null;
  const marker = [...paragraph.querySelectorAll("span")].find((span) =>
    /mso-list:\s*ignore/i.test(styleOf(span)),
  );
  const tag = NUMBERED.test(marker?.textContent ?? "") ? "ol" : "ul";

  marker?.remove();
  return { level: Number(style.match(/level(\d+)/i)?.[1] ?? 1), tag };
}

function gatherWordLists(root) {
  const lists = [];

  for (const paragraph of root.querySelectorAll(`p, ${HEADINGS}`)) {
    const item = readWordItem(paragraph);
    if (
      !item ||
      (lists.length && paragraph.previousElementSibling !== lists[0].element)
    )
      lists.length = 0;
    if (!item) continue;
    while (lists.at(-1)?.level > item.level) lists.pop();
    if (lists.at(-1)?.level === item.level && lists.at(-1).tag !== item.tag)
      lists.pop();
    if (lists.at(-1)?.level !== item.level) {
      const element = root.ownerDocument.createElement(item.tag);
      if (lists.length) lists.at(-1).element.lastElementChild.append(element);
      else paragraph.before(element);
      lists.push({ ...item, element });
    }
    const entry = root.ownerDocument.createElement("li");
    entry.append(...paragraph.childNodes);
    wrapContent(entry, "p");
    lists.at(-1).element.append(entry);
    paragraph.remove();
  }
}

function flattenEmptyLevels(root) {
  for (const list of root.querySelectorAll("ul, ol")) {
    const parent = list.parentElement;
    if (list.previousElementSibling || list.previousSibling?.textContent.trim())
      continue;
    if (parent?.matches("li")) parent.replaceWith(...list.children);
    else if (parent?.matches("ul, ol")) unwrap(list);
  }
}

function cleanLinks(root) {
  for (const link of root.querySelectorAll("a[href]")) {
    const address = link.getAttribute("href");
    if (/^#(cmnt|_msocom|_ftn|ftnt|cite_note)/i.test(address)) link.remove();
    else if (address.startsWith("#")) unwrap(link);
    else if (address.startsWith("https://www.google.com/url?")) {
      const target = new URL(address).searchParams.get("q");
      if (target) link.setAttribute("href", target);
    }
  }
}

function splitBreaks(root) {
  for (const line of root.querySelectorAll("br")) {
    const paragraph = line.closest("p");
    if (paragraph && line.nextSibling) {
      const range = root.ownerDocument.createRange();
      range.setStartAfter(line);
      range.setEndAfter(paragraph.lastChild);
      const rest = root.ownerDocument.createElement("p");
      rest.append(range.extractContents());
      paragraph.after(rest);
    }
    line.remove();
  }
}

function levelHeadings(root) {
  const hasTitle = root.querySelector("h1");

  for (const heading of root.querySelectorAll(HEADINGS)) {
    const level = Number(heading.tagName[1]) + (hasTitle ? 1 : 0);
    const wanted = root.ownerDocument.createElement(level <= 2 ? "h2" : "h3");
    wanted.append(...heading.childNodes);
    heading.replaceWith(wanted);
  }
}

function headTables(root) {
  for (const table of root.querySelectorAll("table")) {
    table.querySelector("caption")?.remove();
    const isPlain = !table.querySelector("th");

    [...table.rows].forEach((row, rowIndex) =>
      [...row.cells].forEach((cell, cellIndex) => {
        const isHead =
          rowIndex === 0 || (cellIndex === 0 && row.cells.length > 1);
        if (isPlain && isHead)
          cell.querySelectorAll("b, strong").forEach(unwrap);
        if (cell.matches("th") === isHead) return;
        const wanted = root.ownerDocument.createElement(isHead ? "th" : "td");
        wanted.append(...cell.childNodes);
        cell.replaceWith(wanted);
      }),
    );
  }
}

function markPictures(root, addPicture) {
  const create = (name, attrs = {}) => {
    const element = root.ownerDocument.createElement("div");
    element.dataset.block = name;
    element.dataset.attrs = JSON.stringify(attrs);
    return element;
  };
  const last = new Map();
  let left = 0;

  for (const image of root.querySelectorAll("img")) {
    const block =
      image.closest("table") ??
      [...root.children].find((child) => child.contains(image));
    const address = image.getAttribute("src") ?? "";
    const alt = cut((image.getAttribute("alt") ?? "").trim(), LONGEST_ALT);
    let part = null;

    if (isDot(image)) {
      image.remove();
      continue;
    }
    if (DATA_PICTURE.test(address)) {
      const photo = create("photo", { alt, upload: addPicture(address) });
      photo.append(create("photoTitle"), create("photoLine"));
      part = create("pictures");
      part.append(photo);
    } else {
      left += 1;
      part = create("gap", {
        kind: "picture",
        text: alt ? `${NOT_COPIED} ${alt}` : NOT_COPIED,
      });
    }
    const place = block ?? image;
    (last.get(place) ?? place).after(part);
    last.set(place, part);
    image.remove();
  }
  return left;
}

const isDot = (image) =>
  [image.getAttribute("width"), image.getAttribute("height")].some(
    (size) => size !== null && Number.parseInt(size, 10) <= SMALLEST_SHOWN,
  );

/** Turns what another program copied into the parts a story knows. */
export function cleanPastedHtml(html, { addPicture, onleft }) {
  if (html.includes("data-pm-slice")) return html;
  const quiet = html.replace(TAG, (tag) =>
    tag.replace(/\sstyle=/i, " data-style="),
  );
  const root = new DOMParser().parseFromString(quiet, "text/html").body;

  root
    .querySelectorAll("style, script, meta, link, title, svg, object, iframe")
    .forEach((element) => element.remove());
  root.querySelectorAll("o\\:p").forEach(unwrap);
  root.querySelectorAll("[data-block], [data-link]").forEach((element) => {
    element.removeAttribute("data-block");
    element.removeAttribute("data-link");
  });
  root.querySelectorAll("[colspan], [rowspan]").forEach((cell) => {
    cell.removeAttribute("colspan");
    cell.removeAttribute("rowspan");
  });
  gatherWordLists(root);
  flattenEmptyLevels(root);
  readMarks(root);
  cleanLinks(root);
  splitBreaks(root);
  levelHeadings(root);
  headTables(root);
  const left = markPictures(root, addPicture);
  if (left) onleft(left);
  root.querySelectorAll("p, h2, h3").forEach((block) => {
    if (!block.textContent.trim() && !block.closest("li, td, th"))
      block.remove();
  });
  root
    .querySelectorAll("[data-style]")
    .forEach((element) => element.removeAttribute("data-style"));
  return root.innerHTML.replaceAll("&nbsp;", " ").trim();
}

/** Makes a file of a picture that stands inside a pasted text. */
export async function toFile(address, name) {
  const blob = await (await fetch(address)).blob();

  return new File([blob], name, { type: blob.type });
}
