export function delegate(root, type, selector, handler, options) {
  root.addEventListener(
    type,
    (event) => {
      const target = event.target.closest?.(selector);
      if (target && root.contains(target)) handler(event, target);
    },
    options,
  );
}

export function onRequestFailure(target, handler, options) {
  target.addEventListener("htmx:error", handler, options);
  target.addEventListener("htmx:response:error", handler, options);
}

export function emit(target, type, detail) {
  target.dispatchEvent(new CustomEvent(type, { bubbles: true, detail }));
}
