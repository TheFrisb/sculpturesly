const locks = new Map();
const watched = new WeakSet();
let inerted = [];

export function lockPage(owner, { inert = false, signal } = {}) {
  locks.set(owner, inert);
  if (signal && !watched.has(owner)) {
    watched.add(owner);
    signal.addEventListener("abort", () => unlockPage(owner), { once: true });
  }
  apply();
}

export function unlockPage(owner) {
  if (locks.delete(owner)) apply();
}

function apply() {
  const active = [...locks]
    .filter(([, inert]) => inert)
    .map(([owner]) => owner)
    .at(-1);

  document.documentElement.toggleAttribute("data-locked", locks.size > 0);
  for (const element of inerted) element.inert = false;
  inerted = [];
  for (
    let node = active;
    node?.parentElement && node !== document.body;
    node = node.parentElement
  ) {
    for (const sibling of node.parentElement.children) {
      if (sibling === node || sibling.inert) continue;
      if (sibling.matches("[data-notices]")) continue;
      sibling.inert = true;
      inerted.push(sibling);
    }
  }
}
