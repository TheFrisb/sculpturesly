export function unfold(details, { signal }) {
  details
    .querySelector("summary")
    .addEventListener(
      "click",
      () =>
        requestAnimationFrame(() =>
          details.querySelector("input:not([type=hidden]), textarea")?.focus(),
        ),
      { signal },
    );
}
