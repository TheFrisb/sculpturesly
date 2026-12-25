import { onCloseRequest } from "../core/close-request.js";
import { dropDoublePress } from "../core/double-press.js";
import { delegate, emit, onRequestFailure } from "../core/events.js";
import { lockPage, unlockPage } from "../core/page-lock.js";
import { readRange, watchAmounts } from "./amounts.js";

const BROAD = window.matchMedia("(min-width: 48rem) and (min-height: 30rem)");
const COLUMN = window.matchMedia("(min-width: 80rem) and (min-height: 30rem)");
const TALL = window.matchMedia("(min-height: 50rem)");
const REDUCED_MOTION = window.matchMedia("(prefers-reduced-motion: reduce)");
const FIELDS = "[data-filters-typed]";
const GROUP = "[data-filter-group]";
const PRESSES =
  "[data-place], [data-filters-open], [data-filters-close], [data-filters-show], [data-filters-clear], [data-filters-all], [data-sort] label, #show-more";
const LEAST_ROOM = 256;
const ENOUGH_ROOM = 304;
const MARGIN = 24;
const SMALL_STEP = 40;
const SCROLL_PAUSE = 120;
const FADE = 200;

const top = (element) => element.getBoundingClientRect().top;
const bottom = (element) => element.getBoundingClientRect().bottom;
const isShown = (element) => Boolean(element?.getClientRects().length);

export function filters(root, { signal }) {
  const header = document.querySelector("[data-header]");
  let unfolded = new Set(["price"]);
  let opener = null;
  let visit = null;
  let sending = null;
  let stopWatching = null;
  let before = null;
  let running = null;
  let isShowDue = false;
  let anchor = null;
  let pressed = null;
  let width = window.innerWidth;
  let resting = 0;

  const find = (selector) => root.querySelector(selector);
  const findAll = (selector) => [...root.querySelectorAll(selector)];
  const form = () => find("#filters");
  const sheet = () => find("[data-filters-sheet]");
  const facets = () => findAll("[data-facet]");
  const isSheetOpen = () => root.dataset.open === "filters";
  const isWaiting = () => root.classList.contains("htmx-request");
  const chips = () => findAll("[data-filters-chip]");

  const getBox = () => {
    if (!BROAD.matches || root.dataset.open) return null;
    return find(COLUMN.matches ? "[data-sort][open]" : `${GROUP}[open]`);
  };

  const setUnfolded = () => {
    const isFolded = BROAD.matches && !(COLUMN.matches && TALL.matches);
    for (const facet of facets()) {
      facet.open =
        (!isFolded || isSheetOpen()) && unfolded.has(facet.dataset.facet);
    }
  };

  const measureColumn = () => {
    const column = COLUMN.matches && sheet();
    if (!column) return;
    const room = window.innerHeight - Math.max(top(column), bottom(header));
    root.style.setProperty("--column", `${Math.round(room)}px`);
  };

  const getEdge = () => {
    const isSplit = getComputedStyle(form()).display === "contents";
    const bar = isSplit ? find("[data-filters-line]") : form();
    const isStuck = getComputedStyle(bar).position === "sticky";
    return bottom(header) + (isStuck ? bar.offsetHeight : 0);
  };

  const showResults = ({ always = false } = {}) => {
    const distance = top(find("#results")) - getEdge();
    if (!always && distance > -1) return;
    window.scrollBy({ top: Math.ceil(distance), behavior: "instant" });
  };

  const focusOn = (...wanted) => {
    const isInView = (element) =>
      isShown(element) &&
      bottom(element) > bottom(header) &&
      top(element) < window.innerHeight;
    (wanted.find(isInView) ?? find("#results")).focus({ preventScroll: true });
  };

  const getRoom = (box) => window.innerHeight - bottom(box) - MARGIN;

  const placeBox = (box) => {
    root.style.removeProperty("--shift");
    const bar = form();
    const panel = box.querySelector("[data-filters-panel]");
    const over =
      panel.getBoundingClientRect().right -
      bar.getBoundingClientRect().right +
      parseFloat(getComputedStyle(bar).paddingRight);
    if (!COLUMN.matches && over > 0) {
      root.style.setProperty("--shift", `${-over}px`);
    }
    const room = Math.max(getRoom(box), LEAST_ROOM);
    root.style.setProperty("--room", `${room}px`);
  };

  const syncModal = () => {
    const panels = {
      filters: sheet(),
      sort: find("[data-sort] [data-filters-panel]"),
    };
    for (const [name, panel] of Object.entries(panels)) {
      if (!panel) continue;
      const isOpen = root.dataset.open === name;
      if (isOpen) {
        panel.setAttribute("role", "dialog");
        panel.setAttribute("aria-modal", "true");
        lockPage(panel, { inert: true, signal });
      } else {
        panel.setAttribute("role", "group");
        panel.removeAttribute("aria-modal");
        unlockPage(panel);
      }
    }
  };

  const dropAdded = () => {
    for (const input of findAll("[data-added]")) input.remove();
  };

  const syncInputs = (inputs) => {
    if (!inputs) dropAdded();
    for (const input of inputs ?? form()?.elements ?? []) {
      if (input.type !== "text") input.checked = input.defaultChecked;
      else if (!amounts.isPending(input)) input.value = input.defaultValue;
    }
  };

  const announce = () => {
    const status = find(isSheetOpen() ? "[data-filters-status]" : "#count");
    const text = status.textContent;
    status.textContent = text.endsWith("\u00a0")
      ? text.trim()
      : `${text.trim()}\u00a0`;
  };

  const isAsShown = (input) =>
    input.type === "text"
      ? input.value === input.defaultValue
      : input.checked === input.defaultChecked;

  const send = () => {
    if (!isWaiting() && [...form().elements].every(isAsShown)) return;
    emit(form(), "filters:send");
  };

  const sendAmounts = (fields) => {
    const facet = fields.closest("[data-facet]");
    const typed = readRange(fields);
    if (typed.join() === readRange(fields, "defaultValue").join()) {
      syncInputs(facet.querySelectorAll("input"));
      if (isWaiting()) send();
      return false;
    }
    if (!typed.some(Boolean)) chooseNone(facet);
    send();
    return true;
  };

  const chooseNone = (facet) => {
    for (const input of facet.querySelectorAll("input")) {
      if (input.type === "text") input.value = "";
      else input.checked = !input.value;
    }
  };

  const isSet = (input) =>
    Boolean(input.value) && (input.type === "text" || input.checked);

  const hasInput = (name, value) =>
    [...form().elements].some(
      (input) =>
        input.name === `${name}-from` ||
        (input.name === name && input.value === value),
    );

  const add = (name, value) => {
    const input = document.createElement("input");
    Object.assign(input, { type: "hidden", name, value });
    input.dataset.added = "";
    form().append(input);
  };

  const follow = (link) => {
    const read = ({ href }) => new URL(href).searchParams;
    const holds = (values, { name, value }) =>
      values.getAll(name).includes(value);
    const wanted = read(link);
    const isOff = link.matches(
      '[aria-pressed="true"]:not([data-pictures-all])',
    );
    const row = isOff ? null : link.closest("[data-pictures]");
    const pictures = [...(row?.querySelectorAll("a") ?? [])].map(read);
    const isAll = link.matches("[data-filters-clear]");
    for (const facet of facets()) {
      const { facet: key } = facet.dataset;
      const isOwn = key === row?.dataset.pictures;
      const inputs = [...facet.querySelectorAll("input")];
      if (isAll || isOwn) chooseNone(facet);
      for (const input of inputs) {
        const isPictured = pictures.some((values) => holds(values, input));
        if (input.type === "text") {
          if (!wanted.has(key) && input.defaultValue) input.value = "";
        } else if (holds(wanted, input)) {
          if (isOwn || !input.defaultChecked) input.checked = true;
        } else if (input.defaultChecked || isPictured) input.checked = false;
      }
      if (!inputs.some(isSet)) chooseNone(facet);
    }
    if (row || isAll) dropAdded();
    for (const [name, value] of wanted) {
      if (!hasInput(name, value)) add(name, value);
    }
    amounts.forget();
    return `${form().action}?${new URLSearchParams(new FormData(form()))}`;
  };

  const amounts = watchAmounts(root, sendAmounts, { signal });

  const begin = (button) => {
    opener = button;
    visit = { url: window.location.href, isWritten: false };
    stopWatching = onCloseRequest(() => close(), { signal });
  };

  const close = ({ isQuiet = false } = {}) => {
    if (!visit) return;
    const isModal = "open" in root.dataset;
    const isSent = amounts.settle() || isWaiting();
    const isChanged = window.location.href !== visit.url;
    visit = null;
    stopWatching();
    if (isSheetOpen()) {
      const open = facets().filter((facet) => facet.open);
      unfolded = new Set(open.map((facet) => facet.dataset.facet));
    }
    delete root.dataset.open;
    find("[data-sort]").open = false;
    if (BROAD.matches && !COLUMN.matches) setUnfolded();
    if (!COLUMN.matches) delete root.dataset.rowStays;
    syncModal();
    if (isQuiet) return;
    const always = isModal && !BROAD.matches;
    if (isSent) isShowDue = always;
    else if (isChanged) {
      showResults({ always });
      if (isModal) announce();
    }
    focusOn(opener);
  };

  const openBox = (group) => {
    close({ isQuiet: true });
    begin(group.firstElementChild);
    group.open = true;
    const panel = group.querySelector("[data-filters-panel]");
    placeBox(group);
    if (getRoom(group) < Math.min(panel.offsetHeight, ENOUGH_ROOM)) {
      showResults({ always: true });
      placeBox(group);
    }
    const first =
      panel.querySelector("[type=radio]:checked") ??
      panel.querySelector("input:not([aria-disabled])");
    first?.focus({ preventScroll: true });
  };

  const openModal = (name, button) => {
    close({ isQuiet: true });
    begin(button);
    root.dataset.open = name;
    if (name === "filters") setUnfolded();
    else find("[data-sort]").open = true;
    syncModal();
    find(`[data-${name === "filters" ? "filters-sheet" : "sort"}]`)
      .querySelector("[data-filters-close]")
      .focus({ preventScroll: true });
  };

  const reveal = (facet) => {
    const options = facet.querySelector("[data-filters-options]");
    options.toggleAttribute("data-revealed", true);
    options
      .querySelector("input:not([aria-disabled])")
      ?.focus({ preventScroll: true });
    const frame = COLUMN.matches
      ? sheet()
      : isSheetOpen()
        ? find("[data-filters-scroll]")
        : facet.querySelector("[data-filters-body]");
    const head = facet.firstElementChild;
    const isStuck = getComputedStyle(head).position === "sticky";
    const start = top(COLUMN.matches ? head : options);
    frame.scrollTop += start - top(frame) - (isStuck ? head.offsetHeight : 0);
  };

  const openFilters = (button) => {
    const facet = document.getElementById(button.dataset.filtersOpen);
    if (COLUMN.matches) {
      window.scrollBy({
        top: top(find("#results").parentElement) - bottom(header),
        behavior: "instant",
      });
      measureColumn();
    } else openModal("filters", button);
    if (!facet) return;
    facet.open = true;
    reveal(facet);
  };

  const rememberPlace = () => {
    anchor = null;
    if (!form()) return;
    const edge = getEdge();
    if (top(find("#results")) >= edge) return;
    const cards = [...(find("#grid")?.children ?? [])];
    const card = cards.find((one) => bottom(one) > edge);
    if (card) anchor = { card, top: top(card) };
  };

  const getPlace = (source) => {
    if (source.dataset.place) return source.dataset.place;
    if (isSheetOpen()) return "sheet";
    return COLUMN.matches ? "column" : "box";
  };

  dropDoublePress(PRESSES, { signal });

  root.addEventListener(
    "click",
    (event) => {
      const control = event.target.closest('[aria-disabled="true"]');
      const isClear = control?.matches("[data-filters-clear]");
      if (!control || (isClear && isWaiting())) return;
      event.preventDefault();
      event.stopPropagation();
      if (!isClear) return;
      amounts.forget();
      syncInputs();
    },
    { capture: true, signal },
  );

  delegate(
    root,
    "click",
    `${GROUP} > summary`,
    (event, summary) => {
      const group = summary.parentElement;
      const isSort = "sort" in group.dataset;
      if (isSheetOpen() || (COLUMN.matches && !isSort)) return;
      event.preventDefault();
      if (group.open) close();
      else if (BROAD.matches) openBox(group);
      else openModal("sort", summary);
    },
    { signal },
  );

  const presses = {
    "[data-filters-open]": openFilters,
    "[data-filters-close]": () => close(),
    "[data-filters-show]": () => close(),
    "[data-filters-all]": (button) => reveal(button.closest("[data-facet]")),
    "button[data-filters-clear]": (button) => {
      amounts.forget();
      chooseNone(button.closest("[data-facet]"));
      send();
    },
  };
  for (const [selector, handle] of Object.entries(presses)) {
    delegate(root, "click", selector, (_event, button) => handle(button), {
      signal,
    });
  }

  delegate(
    root,
    "click",
    "[data-sort] label",
    ({ detail }) => {
      if (detail) setTimeout(close);
    },
    { signal },
  );

  document.addEventListener("pointerdown", ({ target }) => (pressed = target), {
    capture: true,
    signal,
  });

  document.addEventListener(
    "click",
    ({ target }) => {
      if (!visit || !target.isConnected) return;
      if (pressed?.closest("[data-filters-panel], [data-filters-sheet]"))
        return;
      const isBeside = !target.closest(
        `${GROUP}, [data-filters-sheet], button`,
      );
      if (form().contains(target) ? isBeside : getBox()) {
        close({ isQuiet: !root.contains(target) });
      }
    },
    { signal },
  );

  document.addEventListener(
    "focusin",
    ({ target }) => {
      const box = visit && getBox();
      if (box && !box.contains(target)) close({ isQuiet: true });
    },
    { signal },
  );

  delegate(
    root,
    "input",
    `${FIELDS} input`,
    (_event, input) => {
      const isTyped = readRange(input.closest(FIELDS)).some(Boolean);
      const facet = input.closest("[data-facet]");
      for (const option of facet.querySelectorAll("[type=radio]")) {
        option.checked = !isTyped && option.defaultChecked;
      }
    },
    { signal },
  );

  delegate(
    root,
    "change",
    "#filters input",
    (_event, input) => {
      if (input.closest(FIELDS)) return;
      const fields = input.closest("[data-facet]")?.querySelector(FIELDS);
      if (fields) {
        amounts.forget();
        for (const field of fields.querySelectorAll("input")) field.value = "";
      }
      send();
    },
    { signal },
  );

  delegate(
    root,
    "keydown",
    "#filters input",
    (event, input) => {
      if (event.key !== "Enter") return;
      if (input.closest("[data-sort]")) {
        event.preventDefault();
        close();
      } else if (input.closest(FIELDS)) {
        event.preventDefault();
        amounts.settle();
        const panel = isSheetOpen() ? sheet() : getBox();
        panel
          ?.querySelector(isSheetOpen() ? "#sheet-show" : "[data-filters-show]")
          ?.focus({ preventScroll: true });
      }
    },
    { signal },
  );

  root.addEventListener(
    "htmx:config:request",
    ({ detail: { ctx } }) => {
      const source = ctx.sourceElement;
      ctx.request.headers["X-List-Place"] = getPlace(source);
      sending = visit;
      running = source;
      if (source.dataset.place) ctx.request.action = follow(source);
    },
    { signal },
  );

  document.addEventListener(
    "htmx:before:history:restore",
    () => {
      amounts.forget();
      isShowDue = false;
      if (running) emit(running, "htmx:abort");
    },
    { signal },
  );

  window.addEventListener(
    "htmx:before:history:update",
    ({ detail }) => {
      const { history, response, sourceElement } = detail;
      if (!root.contains(sourceElement) || response?.status >= 400) return;
      const { pathname, search } = window.location;
      const isSame = history.path === `${pathname}${search}`;
      if (history.type === "push" && (isSame || sending?.isWritten)) {
        history.type = "replace";
      }
      if (sending && !isSame) sending.isWritten = true;
    },
    { capture: true, signal },
  );

  root.addEventListener(
    "htmx:before:swap",
    ({ detail: { ctx } }) => {
      const active = document.activeElement;
      before = {
        source: ctx.sourceElement,
        isElsewhere: ![document.body, ctx.sourceElement].includes(active),
        cards: find("#grid")?.children.length ?? 0,
        chip: chips().indexOf(ctx.sourceElement),
        isToResults: Boolean(ctx.sourceElement.closest("[data-to-results]")),
        hadFocus: root.contains(active),
        facet: active.closest("[data-facet]"),
        height: find("#list-top").offsetHeight,
        hadRow: isShown(find("#pictures")),
        count: find("#count")?.textContent.trim(),
      };
    },
    { signal },
  );

  const syncTop = () => {
    const isHeld = before.hadRow && (COLUMN.matches || getBox());
    root.toggleAttribute("data-row-stays", Boolean(isHeld));
    root.style.removeProperty("--held");
    const less = before.height - find("#list-top").offsetHeight;
    if (less > 0 && less < SMALL_STEP) {
      root.style.setProperty("--held", `${before.height}px`);
    }
  };

  const moveFocus = () => {
    const { source, chip, isToResults, hadFocus, facet, isElsewhere } = before;
    const main = find("#filters-open");
    const isLost = hadFocus && !root.contains(document.activeElement);
    if (isElsewhere && !isLost) return;
    if (source.id === "sheet-clear") find("#sheet-show").focus();
    else if (chip >= 0) {
      const left = chips();
      focusOn(left[Math.min(chip, left.length - 1)], main);
    } else if (isToResults) focusOn();
    else if (isLost) focusOn(facet?.firstElementChild, main);
  };

  root.addEventListener(
    "htmx:after:swap",
    ({ detail: { ctx } }) => {
      if (ctx.target !== root) {
        const cards = [...ctx.target.children].slice(before.cards);
        const links = cards.map((card) => card.querySelector("a"));
        if (!before.isElsewhere) {
          links.find(Boolean)?.focus({ preventScroll: true });
        }
        find("#count").textContent = find("#shown").textContent;
        return;
      }
      if (!form()) return;
      syncInputs();
      syncTop();
      syncModal();
      measureColumn();
      const box = getBox();
      if (box) placeBox(box);
      if (!root.dataset.open) showResults({ always: isShowDue });
      isShowDue = false;
      moveFocus();
      if (!REDUCED_MOTION.matches) {
        find("#grid")?.animate({ opacity: [0.35, 1] }, { duration: FADE });
      }
      if (find("#count").textContent.trim() === before.count) announce();
    },
    { signal },
  );

  onRequestFailure(
    root,
    () => {
      isShowDue = false;
      syncInputs();
    },
    { signal },
  );

  window.addEventListener(
    "scroll",
    () => {
      measureColumn();
      clearTimeout(resting);
      resting = setTimeout(rememberPlace, SCROLL_PAUSE);
    },
    { passive: true, signal },
  );

  window.addEventListener(
    "resize",
    () => {
      const isTurned = window.innerWidth !== width;
      if (isTurned) root.style.removeProperty("--held");
      if (isTurned && anchor?.card.isConnected) {
        window.scrollBy({
          top: top(anchor.card) - anchor.top,
          behavior: "instant",
        });
      }
      width = window.innerWidth;
      measureColumn();
      const box = getBox();
      if (box && !isShown(box)) {
        close({ isQuiet: true });
        focusOn(find("#filters-open"));
      } else if (box) placeBox(box);
    },
    { signal },
  );

  for (const query of [BROAD, COLUMN]) {
    query.addEventListener(
      "change",
      () => {
        close({ isQuiet: true });
        setUnfolded();
      },
      { signal },
    );
  }

  if (form()) {
    setUnfolded();
    syncInputs();
    syncModal();
    measureColumn();
  }
  root.dataset.ready = "";
}
