export function arrive(element) {
  element.focus({ preventScroll: true });
  element.scrollIntoView({ block: "center" });
}
