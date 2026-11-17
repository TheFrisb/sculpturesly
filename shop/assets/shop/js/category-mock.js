const root = document.querySelector("[data-filters]");

if (root) {
  const form = root.querySelector("form");
  const facets = [...root.querySelectorAll("[data-facet]")];
  const soldOut = form.elements.sold_out;
  const openButton = root.querySelector("[data-filters-open]");
  const closeButton = root.querySelector("[data-filters-close]");
  const activeCount = root.querySelector("[data-active-count]");
  const sortLabel = root.querySelector("[data-sort-label]");
  const grid = document.querySelector("[data-grid]");
  const cards = [...grid.children];
  const empty = document.querySelector("[data-empty]");
  const chips = document.querySelector("[data-chips]");
  const chipTemplate = document.querySelector("[data-chip-template]");
  const desktop = window.matchMedia("(min-width: 64rem)");

  const price = (card) => Number(card.dataset.price);
  const sorts = {
    featured: (a, b) => cards.indexOf(a) - cards.indexOf(b),
    newest: (a, b) => cards.indexOf(b) - cards.indexOf(a),
    price: (a, b) => price(a) - price(b),
    "-price": (a, b) => price(b) - price(a),
  };

  const inputsOf = (facet) => [...facet.querySelectorAll("input")];

  const matches = (card, facet, input) => {
    const value = card.dataset[facet.dataset.key];
    if (facet.dataset.kind !== "range") return value === input.value;
    const [min, max] = input.value.split("-");
    return (
      value !== "" &&
      Number(value) >= Number(min) &&
      (max === "" || Number(value) < Number(max))
    );
  };

  const passes = (card, facet) => {
    const checked = inputsOf(facet).filter((input) => input.checked);
    return (
      checked.length === 0 ||
      checked.some((input) => matches(card, facet, input))
    );
  };

  const shown = (card, skipped) =>
    (soldOut.checked || !("soldOut" in card.dataset)) &&
    facets.every((facet) => facet === skipped || passes(card, facet));

  const labelOf = (input) =>
    input.closest("label").querySelector("[data-label]").textContent;

  const addChip = (input) => {
    const chip = chipTemplate.content.firstElementChild.cloneNode(true);
    chip.querySelector("[data-label]").textContent = labelOf(input);
    chip.setAttribute("aria-label", `Remove ${labelOf(input)}`);
    chip.addEventListener("click", () => {
      input.checked = false;
      update();
    });
    chips.insertBefore(chip, chips.lastElementChild);
  };

  const update = () => {
    const visible = cards.filter((card) => shown(card));
    const pieces = `${visible.length} ${visible.length === 1 ? "piece" : "pieces"}`;
    let active = 0;

    cards.forEach((card) => {
      card.hidden = !visible.includes(card);
    });
    grid.append(...[...cards].sort(sorts[form.elements.sort.value]));
    empty.hidden = visible.length > 0;
    document.querySelectorAll("[data-result-count]").forEach((element) => {
      element.textContent = pieces;
    });
    sortLabel.textContent = form
      .querySelector("[name=sort]:checked")
      .closest("label")
      .textContent.trim();

    chips.querySelectorAll("[data-chip]").forEach((chip) => chip.remove());
    facets.forEach((facet) => {
      const pool = cards.filter((card) => shown(card, facet));
      let selected = 0;

      inputsOf(facet).forEach((input) => {
        const count = pool.filter((card) => matches(card, facet, input)).length;
        input.disabled = count === 0 && !input.checked;
        input.closest("label").querySelector("[data-count]").textContent =
          count;
        if (input.checked) {
          selected += 1;
          addChip(input);
        }
      });
      facet.querySelector("[data-selected]").textContent = selected || "";
      active += selected;
    });
    if (soldOut.checked) {
      active += 1;
      addChip(soldOut);
    }
    chips.hidden = active === 0;
    activeCount.hidden = active === 0;
    activeCount.textContent = active;
  };

  const closePopovers = (target) => {
    root.querySelectorAll("details[open]").forEach((details) => {
      if (!details.contains(target)) details.open = false;
    });
  };

  const setSheetOpen = (open) => {
    if (open === root.hasAttribute("data-open")) return;
    root.toggleAttribute("data-open", open);
    document.documentElement.classList.toggle("overflow-hidden", open);
    (open ? closeButton : openButton).focus();
  };

  form.addEventListener("submit", (event) => event.preventDefault());
  form.addEventListener("change", (event) => {
    if (event.target.name === "sort" && desktop.matches) closePopovers(null);
    update();
  });
  openButton.addEventListener("click", () => setSheetOpen(true));
  document.querySelectorAll("[data-filters-close]").forEach((button) => {
    button.addEventListener("click", () => setSheetOpen(false));
  });
  document.querySelectorAll("[data-filters-clear]").forEach((button) => {
    button.addEventListener("click", () => {
      facets.flatMap(inputsOf).forEach((input) => {
        input.checked = false;
      });
      soldOut.checked = false;
      update();
    });
  });
  document.addEventListener("click", (event) => {
    if (desktop.matches) closePopovers(event.target);
  });
  document.addEventListener("keydown", (event) => {
    if (event.key !== "Escape") return;
    if (root.hasAttribute("data-open")) setSheetOpen(false);
    else closePopovers(null);
  });
  desktop.addEventListener("change", () => {
    setSheetOpen(false);
    closePopovers(null);
  });

  update();
}
