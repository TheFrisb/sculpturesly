export function country(select, { signal }) {
  const follow = (event) => {
    const { target } = event;

    if (target === select || !target.matches?.("[data-country]")) return;
    if (!target.value || target.value === select.value) return;
    if (![...select.options].some(({ value }) => value === target.value)) {
      return;
    }
    select.value = target.value;
    select.dispatchEvent(new Event("change", { bubbles: true }));
  };

  document.addEventListener("change", follow, { signal });
}
