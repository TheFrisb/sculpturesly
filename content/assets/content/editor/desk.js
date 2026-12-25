import { createActions } from "./actions.js";
import { openAdd } from "./add.js";
import { createBehaviour } from "./behaviour.js";
import { createPhotoChoice } from "./choose-photos.js";
import { createEvents, debounce, fill, isNarrow, isSmall } from "./dom.js";
import { createEditor } from "./editor.js";
import { createGutter } from "./gutter.js";
import { createKeep } from "./keep.js";
import { showKeys } from "./keys.js";
import { guardLeaving } from "./leaving.js";
import { createLinks } from "./link.js";
import { createSchema } from "./nodes.js";
import { createNotices } from "./notices.js";
import { createPages } from "./pages.js";
import { createPasting } from "./pasting.js";
import { openPhotoSettings } from "./photo-settings.js";
import { createPhotos } from "./photos.js";
import { createPlaces } from "./places.js";
import { openPreview } from "./preview.js";
import { openPublish } from "./publish.js";
import { createRows } from "./rows.js";
import { createSaver } from "./save.js";
import { createSheet } from "./sheet.js";
import { createShell } from "./shell.js";
import { listenToKeys } from "./shortcuts.js";
import { createStanding } from "./standing.js";
import { createSteps } from "./steps.js";
import { createStops } from "./stops.js";
import {
  normalizeStory,
  readStory,
  readWords,
  toDocument,
  writeStory,
} from "./story.js";
import { createTrouble } from "./trouble.js";
import { MARGIN, followViewport } from "./viewport.js";
import { createViews } from "./views/index.js";
import { createWindows } from "./windows.js";

const REVIEW_AFTER = 600;
const BESIDE_AFTER = 300;

/** Ties the parts of the writing screen together around one story. */
export function createDesk({ opened, server, url, voice }) {
  const events = createEvents();
  const keep = createKeep(opened.id);
  const drawAfterTyping = debounce(() => desk.drawSoon(), BESIDE_AFTER);
  let state = opened;
  let frame = 0;
  let isWhole = false;

  function drawNext() {
    if (frame) return;
    frame = requestAnimationFrame(() => {
      const isBesideToo = isWhole;

      frame = 0;
      isWhole = false;
      desk.shell.draw({ isBesideToo });
      if (isBesideToo) desk.keepFocus();
    });
  }

  const desk = {
    server,
    url,
    events,
    keep,
    id: opened.id,
    editor: null,
    shell: null,
    cards: new Map(Object.entries(opened.cards)),
    photoStories: new Map(),
    views: new Set(),
    stamp: 0,
    hasStarted: false,
    get state() {
      return state;
    },
    get story() {
      return state.state;
    },
    get review() {
      return state.review;
    },
    get urls() {
      return state.urls;
    },
    get materials() {
      return state.materials;
    },
    get topic() {
      return state.topics.find(({ id }) => id === desk.get("topic")) ?? null;
    },
    get opening() {
      return desk.shell.opening;
    },
    get surface() {
      return desk.shell.surface;
    },
    say: (words) => words && voice.say(words),
    interrupt: voice.interrupt,
    get: (name) => desk.editor.state.doc.attrs[name],
    set(name, value, step, key = name) {
      const { view } = desk.editor;
      const { tr } = view.state;

      tr.setDocAttribute(name, value);
      desk.steps.group(tr, key, step);
      view.dispatch(tr);
    },
    learn({ cards = {}, ...values }) {
      let isNew = false;

      state = { ...state, ...values };
      for (const [key, card] of Object.entries(cards)) {
        isNew ||= JSON.stringify(desk.cards.get(key)) !== JSON.stringify(card);
        desk.cards.set(key, card);
      }
      return isNew;
    },
    learnReview(values) {
      desk.learn({ review: { ...state.review, ...values } });
      events.emit("review");
      desk.drawSoon();
    },
    askReview: debounce(askReview, REVIEW_AFTER),
    start() {
      if (desk.hasStarted) return;
      desk.hasStarted = true;
      desk.touch();
      document.body.classList.add("has-started");
    },
    touch() {
      desk.stamp += 1;
      const { view } = desk.editor;
      view.dispatch(view.state.tr.setMeta("addToHistory", false));
    },
    redraw() {
      for (const draw of [...desk.views]) draw();
      desk.touch();
      desk.drawSoon();
    },
    drawSoon() {
      isWhole = true;
      drawNext();
    },
    isDirty: () => desk.saver.isDirty(),
    hasChanges: () => desk.story.has_changes || desk.isDirty(),
    undo: () => desk.steps.undo(),
    redo: () => desk.steps.redo(),
    showKeys,
    openAdd: (options) => openAdd(desk, options),
    openPhoto: (target) => openPhotoSettings(desk, target),
    openPublish() {
      openPublish(desk);
      desk.flush();
    },
    async openPreview(options) {
      if (desk.isOffline()) return desk.explainOffline();
      await desk.flush();
      return openPreview(desk, options);
    },
  };

  desk.steps = createSteps(desk);
  desk.photos = createPhotos(desk);
  desk.rows = createRows(desk);
  desk.stops = createStops(desk);
  desk.links = createLinks(desk);
  desk.notices = createNotices(desk);
  Object.assign(
    desk,
    { notice: desk.notices.show, editLink: desk.links.edit },
    createTrouble(desk),
    createPlaces(desk),
    createPages(desk),
    createPhotoChoice(desk),
    createStanding(desk),
    createActions(desk),
    createWindows(desk),
    createSheet(desk),
  );
  desk.saver = createSaver({
    server,
    url,
    keep,
    read: () => readStory(desk.editor.state.doc),
    write: () => writeStory(desk.editor.state.doc),
    onstatus: desk.showSaving,
    onsaved: learnFromSave,
  });

  function learnFromSave(answer, { isLatest }) {
    const hasNewCards = desk.learn(answer);

    desk.unblock();
    if (isLatest && hasNewCards) desk.redraw();
    else desk.drawSoon();
    events.emit("review");
    desk.showStory();
  }

  async function askReview() {
    if (desk.isDirty()) return;
    const answer = await server.get(url).catch(() => null);

    if (answer?.version === desk.saver.version && !desk.isDirty())
      desk.learnReview(answer.review);
  }

  function follow(transaction) {
    if (!transaction.getMeta("isLoad") && !desk.saver.change())
      desk.warnNoCopy();
    if (transaction.getMeta("history$")) desk.opening.loadCutout();
    desk.rows.follow();
    desk.photos.settle();
  }

  function hear(transaction) {
    desk.steps.note(transaction);
    desk.links.mention.update(transaction);
    if (transaction.docChanged) {
      follow(transaction);
      events.emit("doc", transaction);
    }
    if (isTyping(transaction)) {
      drawNext();
      drawAfterTyping();
    } else desk.drawSoon();
  }

  function draw() {
    desk.drawSoon();
    return false;
  }

  function listen() {
    const { holder, page, back } = desk.shell;

    holder.addEventListener("keydown", desk.stops.press, true);
    document.addEventListener("w:off", ({ target }) => desk.say(target.title));
    document.addEventListener("visibilitychange", () => {
      if (document.visibilityState !== "visible") return;
      desk.checkAgain();
      desk.photos.tick();
    });
    addEventListener("focus", desk.checkAgain);
    addEventListener("offline", () => desk.block("offline"));
    addEventListener("online", () => {
      desk.unblock();
      desk.photos.tick();
      desk.rows.later();
    });
    addEventListener("resize", desk.drawSoon);
    isNarrow.addEventListener("change", desk.drawSoon);
    isSmall.addEventListener("change", desk.drawSoon);
    events.on("photos", desk.drawSoon);
    document.fonts.ready.then(desk.drawSoon);
    desk.pasting.takeDrops(page);
    guardLeaving(desk, back);
    listenToKeys(desk);
    followViewport({
      ...desk.shell.over,
      notices: desk.notices.element,
      onkeyboard: () => desk.showFocus(),
    });
  }

  function putInto(root) {
    desk.pasting = createPasting(desk);
    desk.shell = createShell(desk);
    fill(root, ...desk.shell.element);
    desk.editor = createEditor({
      element: desk.shell.holder,
      schema: createSchema(),
      content: toDocument(opened.data),
      behaviour: createBehaviour(desk),
      views: createViews(desk),
      onchange: hear,
      props: {
        attributes: {
          id: "story-text",
          class: "j-prose",
          role: "textbox",
          tabindex: "0",
          "aria-multiline": "true",
          "aria-label": "Story text",
          spellcheck: "true",
          lang: "en-GB",
        },
        scrollMargin: MARGIN,
        scrollThreshold: MARGIN,
        handleKeyDown: (_view, event) => desk.links.mention.press(event),
        handleDOMEvents: { focus: draw, blur: draw },
        ...desk.pasting.props,
      },
    });
    desk.surface.prepend(createGutter(desk, desk.surface).element);
  }

  return {
    /** Shows the story, and brings back words that had not reached the shop. */
    async begin(root) {
      const { data } = opened;

      putInto(root);
      desk.saver.begin(opened, {
        data: normalizeStory(desk.editor.schema, data),
      });
      listen();
      desk.opening.loadCutout();
      desk.rows.refresh();
      desk.shell.draw();
      desk.showStory();
      desk.showArrival(root.dataset.note);
      if ((await desk.bringBack()) || !isEmptyStory(data)) return;
      desk.start();
      desk.opening.title.focus();
    },
  };
}

const isTyping = (transaction) =>
  transaction.docChanged &&
  !["step", "history$", "isLoad"].some((name) => transaction.getMeta(name));

const isEmptyStory = ({ title, standfirst, body }) =>
  ![title, standfirst, readWords(body)].some((text) => text.trim());
