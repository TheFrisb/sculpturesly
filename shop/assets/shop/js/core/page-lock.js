const locks = new Map();

export function lockPage(owner, { inert = false, signal } = {}) {
  locks.set(owner, inert);
  signal?.addEventListener("abort", () => unlockPage(owner));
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
  for (const element of document.body.children) {
    element.inert = Boolean(active) && !element.contains(active);
  }
}
