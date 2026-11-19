export function print(button, { signal }) {
  button.addEventListener("click", () => window.print(), { signal });
}
