import { delegate, onRequestFailure } from "../core/events.js";
import { savePieces } from "./saved.js";

const WORDS = ["none", "one", "two", "three", "four", "five"];
const NEITHER = "neither";
const LEAVE_AFTER = 1100;
const LEAVE_AFTER_RESULT = 1700;

const fly = (from, picture) => {
  const start = from.getBoundingClientRect();
  const end = picture.getBoundingClientRect();
  if (
    !end.height ||
    window.matchMedia("(prefers-reduced-motion: reduce)").matches
  ) {
    return;
  }
  const x = start.x + start.width / 2 - end.x - end.width / 2;
  const y = start.y + start.height / 2 - end.y - end.height / 2;
  picture.animate(
    [
      {
        transform: `translate(${x}px, ${y}px) scale(${start.height / end.height})`,
        opacity: 0,
      },
      { opacity: 1, offset: 0.25 },
      { transform: "none" },
    ],
    { duration: 750, easing: "cubic-bezier(0.22, 1, 0.36, 1)" },
  );
};

export function choose(root, { signal }) {
  const find = (name) => root.querySelector(`[data-choose-${name}]`);
  const [game, end, status, next, title, words, save, all] = [
    "game",
    "end",
    "status",
    "next",
    "title",
    "words",
    "save",
    "all",
  ].map(find);
  const shelf = [...find("shelf").children];
  const pairs = [...root.querySelectorAll("[data-pair]")];
  const kept = new Map();
  const answered = new Set();
  let at = 0;
  let leaving = 0;

  const getKeptPicture = (piece) =>
    root.querySelector(`[data-kept-piece="${piece}"] img`);

  const load = (index) => {
    for (const button of pairs[index].querySelectorAll("[data-choose-pick]")) {
      getKeptPicture(button.dataset.piece).loading = "eager";
    }
    for (const image of pairs[index + 1]?.querySelectorAll("img") ?? []) {
      image.loading = "eager";
    }
  };

  const mark = (pair) => {
    const choice = kept.get(pair)?.choice;
    pair.toggleAttribute("data-chosen", Boolean(choice));
    for (const button of pair.querySelectorAll("[data-choose-pick]")) {
      const isKept = button.dataset.choosePick === choice;
      button.setAttribute("aria-pressed", String(isKept));
    }
  };

  const say = (pair, text) => {
    if (pair === pairs[at] && kept.has(pair)) status.textContent = text;
  };

  const send = (pair, choice) => {
    answered.delete(pair);
    window.htmx.ajax("POST", root.dataset.url, {
      source: pair,
      target: pair,
      swap: "innerMorph",
      values: { pair: pair.dataset.pair, choice, round: root.dataset.round },
    });
  };

  const open = (index, { focus = true } = {}) => {
    clearTimeout(leaving);
    at = index;
    load(at);
    game.hidden = false;
    end.hidden = true;
    pairs.forEach((pair, place) => {
      pair.hidden = place !== at;
    });
    shelf.forEach((slot, place) => {
      slot.toggleAttribute("data-now", place === at);
    });
    status.textContent = `Pair ${at + 1} of ${pairs.length}`;
    if (focus) pairs[at].querySelector("h3").focus({ preventScroll: true });
  };

  const countAgreed = () => {
    const shares = [...kept]
      .filter(([pair]) => answered.has(pair))
      .map(([pair, { choice }]) =>
        Number(pair.querySelector("[data-left]")?.dataset[choice]),
      )
      .filter((share) => !Number.isNaN(share));
    return [shares.filter((share) => share >= 50).length, shares.length];
  };

  const finish = () => {
    clearTimeout(leaving);
    const pieces = [...kept.values()].map(({ piece }) => piece);
    const word = WORDS[pieces.length] ?? String(pieces.length);
    const [agreed, counted] = countAgreed();
    const isOne = pieces.length === 1;

    game.hidden = true;
    end.hidden = false;
    for (const item of root.querySelectorAll("[data-kept-piece]")) {
      item.hidden = !pieces.includes(Number(item.dataset.keptPiece));
    }
    end.style.setProperty("--kept", Math.max(pieces.length, 1));
    save.hidden = pieces.length === 0;
    save.disabled = false;
    save.textContent = isOne ? "Save it" : `Save all ${word}`;
    all.hidden = pieces.length > 0;
    if (pieces.length === 0) {
      title.textContent = "None of them. Fair enough.";
      words.textContent = "There are plenty more to say no to.";
    } else {
      title.textContent = `${isOne ? "This one is" : `These ${word} are`} yours to argue about.`;
      words.textContent = counted
        ? `Most visitors agree with you on ${agreed} of ${counted}.`
        : "Your votes are counted. There are too few yet to compare.";
    }
    title.focus({ preventScroll: true });
    if (end.getBoundingClientRect().top < 0) root.scrollIntoView();
  };

  const move = () => (at + 1 < pairs.length ? open(at + 1) : finish());

  const leave = (wait) => {
    clearTimeout(leaving);
    leaving = setTimeout(move, wait);
  };

  delegate(
    root,
    "click",
    "[data-choose-pick]",
    (event, button) => {
      const pair = button.closest("[data-pair]");
      const choice = button.dataset.choosePick;
      if (kept.get(pair)?.choice === choice) return;
      const piece = Number(button.dataset.piece);
      const picture = getKeptPicture(piece);
      const copy = picture.cloneNode();

      load(at);
      kept.set(pair, { choice, piece });
      mark(pair);
      send(pair, choice);
      copy.loading = "eager";
      copy.className = picture.classList.contains("mix-blend-multiply")
        ? "mix-blend-multiply"
        : "";
      copy.alt = pair.querySelector(
        `[data-side="${choice}"] .choose-name`,
      ).textContent;
      shelf[at].replaceChildren(copy);
      fly(button.querySelector("img"), copy);
      leave(LEAVE_AFTER);
    },
    { signal },
  );

  next.addEventListener(
    "click",
    () => {
      const pair = pairs[at];
      const note = document.createElement("span");
      note.textContent = "Neither";
      shelf[at].replaceChildren(note);
      kept.delete(pair);
      mark(pair);
      send(pair, NEITHER);
      move();
    },
    { signal },
  );

  root.addEventListener(
    "htmx:after:swap",
    (event) => {
      const pair = event.target.closest?.("[data-pair]");
      if (!pair) return;
      answered.add(pair);
      mark(pair);
      say(pair, pair.querySelector("[data-said]")?.dataset.said ?? "");
      if (
        pair === pairs[at] &&
        kept.has(pair) &&
        !game.hidden &&
        pair.querySelector("[data-left]")
      ) {
        leave(LEAVE_AFTER_RESULT);
      }
    },
    { signal },
  );

  onRequestFailure(
    root,
    (event) => {
      const pair = event.target.closest?.("[data-pair]");
      if (!pair) return;
      event.stopPropagation();
      say(pair, "Kept. Your vote could not be counted.");
    },
    { signal },
  );

  pairs[0].addEventListener("load", () => load(0), {
    capture: true,
    once: true,
    signal,
  });

  signal.addEventListener("abort", () => clearTimeout(leaving));

  save.addEventListener(
    "click",
    () => {
      savePieces([...kept.values()].map(({ piece }) => piece));
      save.disabled = true;
      save.textContent = "Saved";
    },
    { signal },
  );

  find("again").addEventListener(
    "click",
    () => {
      kept.clear();
      answered.clear();
      pairs.forEach(mark);
      shelf.forEach((slot) => slot.replaceChildren());
      open(0);
    },
    { signal },
  );
}
