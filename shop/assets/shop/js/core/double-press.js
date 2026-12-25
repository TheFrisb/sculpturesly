const PAUSE = 500;
const REACH = 24;

export function dropDoublePress(selector, { signal }) {
  let last = null;

  document.addEventListener(
    "click",
    (event) => {
      if (!event.detail) return;
      const { clientX: x, clientY: y, timeStamp: at } = event;
      const label = event.target.closest("label");
      const isSecond =
        last !== null &&
        at - last.at < PAUSE &&
        Math.hypot(x - last.x, y - last.y) < REACH &&
        !(label && label === last.label);
      if (isSecond) {
        event.preventDefault();
        event.stopImmediatePropagation();
      } else if (event.target.closest(selector)) {
        last = { at, x, y, label };
      }
    },
    { capture: true, signal },
  );
}
