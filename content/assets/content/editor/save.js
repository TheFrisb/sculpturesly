import { sameStory } from "./story.js";

const PAUSE = 2000;
const LONGEST = 10000;
const APART = 5000;
const SLOW = 10000;
const SILENT = 60000;
const WAITS = [5000, 15000, 30000];
const KEEPALIVE_LIMIT = 60000;
const STOPPED = new Set(["offline", "signed_out", "challenge", "broken"]);

/** Sends the text after each pause, and again until the shop has it. */
export function createSaver({
  server,
  url,
  keep,
  read,
  write,
  onstatus,
  onsaved,
}) {
  let version = 0;
  let savedAt = null;
  let lastSaved = null;
  let changes = 0;
  let sentChanges = 0;
  let firstChange = 0;
  let lastChange = 0;
  let lastStart = 0;
  let failures = 0;
  let failedAt = 0;
  let troubleSince = 0;
  let timer = 0;
  let slowTimer = 0;
  let running = null;
  let isHeld = false;
  let wasTroubled = false;
  let leftWith = -1;
  let status = { kind: "saved" };

  const isDirty = () => changes !== sentChanges;

  function show(kind, extra = {}) {
    status = { kind, savedAt, ...extra };
    if (STOPPED.has(kind) || kind === "failed") wasTroubled = true;
    onstatus(status);
  }

  function showSaved() {
    const isAgain = wasTroubled;

    wasTroubled = false;
    show("saved", { isAgain });
  }

  function plan() {
    clearTimeout(timer);
    if (running || isHeld || !isDirty()) return;
    let at = Math.min(lastChange + PAUSE, firstChange + LONGEST);

    at = Math.max(at, lastStart + APART);
    if (failures)
      at = Math.max(at, failedAt + WAITS[Math.min(failures, WAITS.length) - 1]);
    timer = setTimeout(save, Math.max(0, at - Date.now()));
  }

  function change() {
    if (!isDirty()) firstChange = Date.now();
    changes += 1;
    lastChange = Date.now();
    const isKept = keep.write(version, write());
    plan();
    return isKept;
  }

  function watchTrouble() {
    clearTimeout(slowTimer);
    const since = troubleSince || lastStart;
    const elapsed = Date.now() - since;

    if (STOPPED.has(status.kind)) return;
    if (elapsed >= SILENT) return show("failed");
    if (elapsed >= SLOW) show("slow");
    slowTimer = setTimeout(
      watchTrouble,
      (elapsed >= SLOW ? SILENT : SLOW) - elapsed,
    );
  }

  async function send({ keepalive = false, isChosen = false } = {}) {
    const data = read();
    const sent = changes;
    const isSmall = JSON.stringify(data).length < KEEPALIVE_LIMIT;

    lastStart = Date.now();
    if (!failures) show("saving");
    watchTrouble();
    try {
      const answer = await server.post(
        url,
        { version, window: keep.name, data, is_chosen: isChosen },
        { keepalive: keepalive && isSmall },
      );
      clearTimeout(slowTimer);
      version = answer.version;
      savedAt = answer.saved_at;
      lastSaved = data;
      sentChanges = Math.max(sentChanges, sent);
      firstChange = Date.now();
      failures = 0;
      troubleSince = 0;
      if (!isDirty()) keep.clear();
      showSaved();
      onsaved(answer, { data, isLatest: !isDirty() });
      return true;
    } catch (error) {
      clearTimeout(slowTimer);
      failures += 1;
      failedAt = Date.now();
      troubleSince ||= lastStart;
      if (error.code === "story_changed_elsewhere") {
        isHeld = true;
        show("clash");
      } else if (error.kind === "refused" || error.kind === "missing")
        show("broken", { text: error.text });
      else if (STOPPED.has(error.kind)) show(error.kind, { text: error.text });
      else {
        if (STOPPED.has(status.kind)) show("saving");
        watchTrouble();
      }
      return false;
    }
  }

  async function save(options) {
    clearTimeout(timer);
    while (running) await running;
    if ((isHeld && !options?.isChosen) || !isDirty()) return !isDirty();
    if (!options && !failures && lastSaved && sameStory(read(), lastSaved)) {
      sentChanges = changes;
      keep.clear();
      return true;
    }
    running = send(options);
    const isDone = await running;
    running = null;
    plan();
    return isDone;
  }

  /** Does what changes the story in the shop while no save is on its way. */
  async function during(run) {
    clearTimeout(timer);
    while (running) await running;
    const doing = run(sentChanges);
    running = doing.catch(() => {});
    try {
      return await doing;
    } finally {
      running = null;
      plan();
    }
  }

  function leave() {
    if (!isDirty() || isHeld || leftWith === changes) return;
    leftWith = changes;
    const leaving = send({ keepalive: true });
    if (running) return;
    running = leaving;
    leaving.then(() => {
      running = null;
      plan();
    });
  }

  function retry() {
    if (!isDirty() || isHeld) return;
    save();
  }

  document.addEventListener("visibilitychange", () => {
    if (document.visibilityState === "hidden") leave();
    else retry();
  });
  window.addEventListener("pagehide", leave);
  window.addEventListener("online", () => {
    if (isDirty()) retry();
    else showSaved();
  });
  window.addEventListener("focus", () => failures && retry());
  window.addEventListener("offline", () => show("offline"));

  return {
    change,
    save,
    during,
    retry,
    begin(state, { data, upTo = changes }) {
      version = state.version;
      savedAt = state.state.saved_at ?? state.state.public_version_at;
      isHeld = false;
      failures = 0;
      troubleSince = 0;
      sentChanges = upTo;
      lastSaved = isDirty() ? null : data;
      wasTroubled = false;
      showSaved();
    },
    resume(copy) {
      version = copy.version;
      changes += 1;
      firstChange = lastChange = Date.now();
    },
    release() {
      isHeld = false;
      failures = 0;
    },
    isDirty,
    get isHeld() {
      return isHeld;
    },
    get isBusy() {
      return running !== null;
    },
    get status() {
      return status;
    },
    get version() {
      return version;
    },
    get changes() {
      return changes;
    },
  };
}
