import { count, field, h, put, setValue, write } from "../dom.js";
import { day } from "../dates.js";
import { cut } from "../story.js";
import { toolButton } from "../views/part.js";
import { group } from "./group.js";

const SITE = "sculpturesly";

/** Returns typed words as the letters of an address, with the hyphen just typed. */
const toSlug = (words) =>
  words
    .toLowerCase()
    .replace(/[\s_]+/g, "-")
    .replace(/[^a-z0-9-]/g, "")
    .replace(/-{2,}/g, "-")
    .replace(/^-/, "");
const withoutEnd = (slug) => slug.replace(/-$/, "");

/** Shows the story as a search result, with its words and its address. */
export function createSearch(desk) {
  const place = h("small", {});
  const name = h("strong", {});
  const line = h("p", {});
  const result = h("div", { class: "w-result" }, place, name, line);
  const title = h("input", {
    type: "text",
    maxlength: 70,
    oninput: () =>
      desk.set("search_title", cut(title.value, 70), "the search title"),
  });
  const description = h("textarea", {
    maxlength: 200,
    oninput: () =>
      desk.set(
        "search_description",
        cut(description.value.replace(/\n/g, " "), 200),
        "the search description",
      ),
  });
  const slug = h("input", {
    type: "text",
    maxlength: 80,
    autocapitalize: "off",
    spellcheck: "false",
    oninput: () => {
      setValue(slug, toSlug(slug.value));
      desk.set("slug", withoutEnd(slug.value), "the address");
    },
    onchange: () => setValue(slug, withoutEnd(slug.value)),
  });
  const counts = {
    title: h("p", { class: "w-help" }),
    description: h("p", { class: "w-help" }),
  };
  const fields = h(
    "div",
    { class: "w-fields", hidden: true },
    field("Search title", title, { name: "search_title" }),
    counts.title,
    field("Search description", description, { name: "search_description" }),
    counts.description,
  );
  const change = toolButton("Change", () => {
    fields.hidden = !fields.hidden;
    put(change, "aria-expanded", String(!fields.hidden));
    if (!fields.hidden) title.focus();
  });
  const addressName = h("h3", { class: "w-label" }, "Address");
  const address = h("p", { class: "w-address" });
  const addressNote = h("p", { class: "w-help" });
  const slugField = h(
    "div",
    { hidden: true },
    field("Address", slug, {
      help: "Small letters, numbers and hyphens.",
      name: "slug",
    }),
  );
  const changeAddress = toolButton("Change the address", () => openAddress());
  const element = group(
    "In search results",
    "search",
    result,
    change,
    fields,
    addressName,
    address,
    slugField,
    addressNote,
    changeAddress,
  );

  put(change, "aria-expanded", "false");
  function describeAddress(path) {
    const isOpen = !slugField.hidden;

    if (desk.story.published_at)
      return isOpen || desk.story.path !== `/blog/${path}/`
        ? `Public since ${day(desk.story.published_at)}. If you change it, the old address leads to the new one.`
        : "";
    if (isOpen && !slug.value) return "It comes from the title.";
    return path && !desk.get("slug") && /-\d+$/.test(path)
      ? "Another story has the shorter address."
      : "";
  }

  function openAddress() {
    slugField.hidden = false;
    addressName.hidden = address.hidden = changeAddress.hidden = true;
    if (!slug.value) setValue(slug, desk.review.address);
    slug.focus();
  }

  return {
    element,
    openFields() {
      fields.hidden = false;
      put(change, "aria-expanded", "true");
      return title;
    },
    openAddress() {
      openAddress();
      return slug;
    },
    draw() {
      const shown = desk.get("search_title") || desk.get("title") || "Title";
      const whole = `${shown} · ${SITE}`;
      const words =
        desk.get("search_description") ||
        desk.get("standfirst") ||
        "The answer";
      const path = desk.get("slug") || desk.review.address;

      write(place, `${SITE}.com › blog${path ? ` › ${path}` : ""}`);
      write(
        name,
        whole.length > 60 ? `${whole.slice(0, 58).trimEnd()} …` : whole,
      );
      write(
        line,
        words.length > 158 ? `${words.slice(0, 155).trimEnd()} …` : words,
      );
      setValue(title, desk.get("search_title"));
      setValue(description, desk.get("search_description"));
      if (withoutEnd(slug.value) !== desk.get("slug"))
        setValue(
          slug,
          desk.get("slug") || (slugField.hidden ? "" : slug.value),
        );
      write(
        counts.title,
        `${count(whole.length, "1 letter", "{n} letters")} with the name of the shop. After 60 the rest may be cut off.`,
      );
      write(
        counts.description,
        `${count(desk.get("search_description").length, "1 letter", "{n} letters")}. Between 120 and 155 fits best.`,
      );
      write(address, path ? `/blog/${path}/` : "It comes from the title.");
      write(addressNote, describeAddress(path));
      addressNote.hidden = !addressNote.textContent;
    },
  };
}
