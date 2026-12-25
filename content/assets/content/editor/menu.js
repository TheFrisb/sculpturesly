import { h, icon, isNarrow, setOff, isOff } from "./dom.js";
import { openDialog } from "./dialog.js";

/** Opens a short list of things to do, and does the chosen one. */
export function openMenu({ title, items, anchor = null, onclose }) {
  let chosen = null;
  const hasIcons = items.some((item) => item.icon);
  const list = h(
    "div",
    { class: "w-menu", role: "menu", "aria-label": title },
    items.map((item) => {
      const entry = h(
        "button",
        {
          type: "button",
          role: item.isOn === undefined ? "menuitem" : "menuitemcheckbox",
          "aria-checked": item.isOn === undefined ? null : String(item.isOn),
          tabindex: "-1",
          class: `w-menu-item ${item.isOn ? "is-on" : ""}`,
          onclick: () => {
            if (isOff(entry)) return;
            chosen = item;
            dialog.close();
          },
        },
        item.icon ? icon(item.icon) : null,
        hasIcons && !item.icon ? h("span", { class: "w-icon" }) : null,
        h(
          "span",
          {},
          h("strong", {}, item.label),
          item.help ? h("small", {}, item.help) : null,
        ),
      );
      if (item.off) setOff(entry, item.off);
      return entry;
    }),
  );
  const entries = [...list.children];

  list.addEventListener("keydown", (event) => {
    const at = entries.indexOf(document.activeElement);
    const next = {
      ArrowDown: (at + 1) % entries.length,
      ArrowUp: (at - 1 + entries.length) % entries.length,
      Home: 0,
      End: entries.length - 1,
    }[event.key];
    const letter = event.key.toLowerCase();
    const named =
      event.key.length === 1 && !event.ctrlKey && !event.metaKey
        ? [...entries.keys()]
            .map((offset) => (at + 1 + offset) % entries.length)
            .find((index) =>
              items[index].label.toLowerCase().startsWith(letter),
            )
        : undefined;

    if (next === undefined && named === undefined) return;
    event.preventDefault();
    entries[next ?? named].focus();
  });
  const dialog = openDialog({
    title,
    name: "is-menu",
    body: list,
    focus: entries[0],
    onclose() {
      if (chosen) chosen.run();
      else onclose?.();
    },
  });

  if (anchor && !isNarrow.matches) place(dialog, anchor);
  return dialog;
}

function place(dialog, anchor) {
  const box = anchor.getBoundingClientRect();
  const room = innerHeight - box.bottom - 12;
  const height = dialog.offsetHeight;
  const top =
    room >= height ? box.bottom + 6 : Math.max(12, box.top - height - 6);

  dialog.style.setProperty(
    "--top",
    `${Math.min(top, innerHeight - height - 12)}px`,
  );
  dialog.style.setProperty(
    "--left",
    `${Math.max(12, Math.min(box.left, innerWidth - dialog.offsetWidth - 12))}px`,
  );
  dialog.classList.add("is-placed");
}
