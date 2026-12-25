import { button, h, put } from "./dom.js";

const WIDTHS = [
  { label: "Phone", width: 390 },
  { label: "Laptop", width: 1280 },
];

/** Shows the story as readers will see it, on a phone or a laptop. */
export async function openPreview(desk, { version = null, onclose } = {}) {
  const opener = document.activeElement;
  const top = window.scrollY;
  const query = version ? `?version=${version}` : "";
  const frame = h("iframe", {
    title: "Preview",
    src: `${desk.urls.preview}${query}`,
  });
  const stage = h("div", { class: "w-stage" }, frame);
  const back = button("Back to writing", close, { class: "w-button is-main" });
  const buttons = WIDTHS.map(({ label, width }) =>
    button(label, () => show(width), { "data-width": width }),
  );
  const dialog = h(
    "dialog",
    { class: "w-preview", "aria-label": "Preview" },
    h(
      "div",
      { class: "w-preview-bar" },
      back,
      h(
        "span",
        {
          class: "w-choice-row",
          role: "group",
          "aria-label": "Width of the page",
        },
        buttons,
      ),
    ),
    stage,
  );

  function show(width) {
    const scale = Math.min(1, stage.clientWidth / width);

    frame.style.width = `${width}px`;
    frame.style.height = `${stage.clientHeight / scale}px`;
    frame.style.scale = String(scale);
    frame.style.marginLeft = `${Math.max(0, (stage.clientWidth - width * scale) / 2)}px`;
    for (const control of buttons)
      put(
        control,
        "aria-pressed",
        String(Number(control.dataset.width) === width),
      );
  }

  function close() {
    dialog.close();
  }

  const resize = () =>
    show(
      Number(
        buttons.find(
          (control) => control.getAttribute("aria-pressed") === "true",
        ).dataset.width,
      ),
    );

  dialog.addEventListener("close", () => {
    removeEventListener("resize", resize);
    dialog.remove();
    window.scrollTo({ top, behavior: "instant" });
    opener?.focus({ preventScroll: true });
    onclose?.();
  });
  document.body.append(dialog);
  dialog.showModal();
  back.focus();
  show(WIDTHS[0].width);
  addEventListener("resize", resize);
}
