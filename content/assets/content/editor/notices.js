import { button, h, sign } from "./dom.js";

/** Shows the lines under the bar, each until it is settled or closed. */
export function createNotices(desk) {
  const shown = new Map();
  const element = h("div", { class: "w-notices" });

  function show({
    key,
    title = "",
    text = "",
    buttons = [],
    tone = "",
    canClose = true,
    isSpoken = true,
    isUrgent = false,
  }) {
    const known = shown.get(key);
    const id = `w-notice-${encodeURIComponent(key)}`;
    const row = h(
      "section",
      {
        class: `w-notice ${tone ? `is-${tone}` : ""}`,
        "data-key": key,
        tabindex: "-1",
        "aria-labelledby": id,
      },
      h(
        "div",
        { class: "w-notice-words", id },
        title ? h("strong", {}, title) : null,
        text ? h("p", {}, text) : null,
      ),
      h(
        "span",
        { class: "w-moves" },
        buttons.map(({ label, run, isMain, ...props }) =>
          button(label, run, {
            class: `w-button is-small ${isMain ? "is-main" : ""}`,
            ...props,
          }),
        ),
        canClose ? sign("close", "Close", () => hide(key)) : null,
      ),
    );

    if (known?.isEqualNode(row)) return known;
    if (known) known.replaceWith(row);
    else element.append(row);
    shown.set(key, row);
    if (isSpoken) {
      const words = [title, text].filter(Boolean).join(" ");
      if (isUrgent) desk.interrupt(words);
      else desk.say(words);
    }
    return row;
  }

  function hide(key) {
    const row = shown.get(key);
    if (!row) return;
    const hadFocus = row.contains(document.activeElement);

    shown.delete(key);
    row.remove();
    if (hadFocus) desk.focusLast();
  }

  return { element, show, hide };
}
