import { h } from "../dom.js";

/** Makes one group beside the text, with its heading. */
export const group = (title, name, ...children) =>
  h(
    "section",
    {
      class: "w-group-box",
      "aria-labelledby": `w-${name}`,
      "data-group": name,
    },
    h("h2", { id: `w-${name}`, tabindex: "-1" }, title),
    children,
  );
