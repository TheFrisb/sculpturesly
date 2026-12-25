import { createVoice } from "./announce.js";
import { createDesk } from "./desk.js";
import { addSprite, button, fill, h } from "./dom.js";
import { createServer } from "./server.js";

const REASONS = {
  offline: "No connection. The story opens when it is back.",
  signed_out: "You are signed out. Sign in, then load this page again.",
  missing: "This story is not there any more.",
};
const root = document.querySelector("[data-write]");
const voice = createVoice();

addSprite();
load();

async function load() {
  const { state: url } = root.dataset;
  const server = createServer(url);

  removeEventListener("online", load);
  fill(root, h("p", { class: "w-loading" }, "Opening the story"));
  try {
    const opened = await server.get(url);
    await createDesk({ opened, server, url, voice }).begin(root);
  } catch (error) {
    explain(error.kind);
    if (!error.kind) throw error;
  }
}

function explain(kind) {
  const { signIn } = root.dataset;
  const words = kind
    ? (REASONS[kind] ?? "The shop does not answer.")
    : "The story cannot be opened here. Load this page again.";

  fill(
    root,
    h(
      "div",
      { class: "w-loading", role: "alert" },
      h("p", {}, words),
      button("Try again", kind ? load : () => location.reload(), {
        class: "w-button is-main",
      }),
      kind === "signed_out"
        ? h("a", { class: "w-button", href: signIn }, "Sign in")
        : null,
    ),
  );
  if (kind) addEventListener("online", load, { once: true });
}
