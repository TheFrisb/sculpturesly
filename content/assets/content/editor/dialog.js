import { h, nextId, sign } from "./dom.js";

/** Opens a window over the page and gives the focus back when it closes. */
export function openDialog({
  title,
  name = "",
  body,
  foot = null,
  focus = null,
  isRead = false,
  onclose,
}) {
  const id = nextId();
  const opener = document.activeElement;
  const heading = h("h2", { id, tabindex: "-1" }, title);
  const dialog = h(
    "dialog",
    { class: `w-dialog ${name}`, "aria-labelledby": id },
    h(
      "div",
      { class: "w-dialog-head" },
      heading,
      sign("close", "Close", () => dialog.close()),
    ),
    h("div", { class: "w-dialog-body", tabindex: isRead ? "0" : null }, body),
    foot ? h("div", { class: "w-dialog-foot" }, foot) : null,
  );

  dialog.addEventListener("close", () => {
    dialog.remove();
    if (opener?.isConnected && document.activeElement === document.body)
      opener.focus({ preventScroll: true });
    onclose?.();
  });
  dialog.addEventListener("click", (event) => {
    if (event.target === dialog && name !== "is-question") dialog.close();
  });
  document.body.append(dialog);
  dialog.showModal();
  (focus ?? heading).focus();
  return dialog;
}

/** Asks a question and returns the value of the pressed button, or null. */
export function ask({ title, text, buttons, body = null }) {
  return new Promise((resolve) => {
    let answer = null;
    const dialog = openDialog({
      title,
      name: "is-question",
      body: [text ? h("p", {}, text) : null, body],
      foot: buttons.map(({ label, value, isMain, isDanger }) =>
        h(
          "button",
          {
            type: "button",
            class: `w-button ${isMain ? "is-main" : ""} ${isDanger ? "is-danger" : ""}`,
            onclick: () => {
              answer = value;
              dialog.close();
            },
          },
          label,
        ),
      ),
      onclose: () => resolve(answer),
    });
  });
}
