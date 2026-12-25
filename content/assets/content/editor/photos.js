import { count, debounce, device, h } from "./dom.js";
import { whatIsMissing } from "./photo-facts.js";

const LONGEST = 2560;
const SMALLEST = 240;
const LARGEST_FILE = 12 * 1024 * 1024;
const FINE_FILE = 3 * 1024 * 1024;
const QUALITY = 0.92;
const AT_ONCE = 2;
const APART = 2000;
const WAITS = [5000, 15000, 30000];
const SENT_AS_IS = new Set(["image/jpeg", "image/png", "image/webp"]);
const PICTURE = /^image\/|\.(jpe?g|png|webp|avif|heic|heif)$/i;

/** Makes photos smaller in the browser, sends them two at a time and tries again. */
export function createPhotos(desk) {
  const items = new Map();
  const finished = new Map();
  const changed = new Map();
  let lastStart = 0;
  let timer = 0;
  let batch = 0;

  const list = () => [...items.values()];
  const listUsed = () => (items.size ? list().filter(isUsed) : []);
  const active = () => list().filter(({ state }) => state === "sending");

  function isUsed({ id }) {
    const { doc } = desk.editor.state;
    let isFound = doc.attrs.photo_upload === id;

    doc.descendants(({ attrs }) => {
      if (attrs.upload === id) isFound = true;
      return !isFound;
    });
    return isFound;
  }

  function update(item, values) {
    Object.assign(item, values);
    item.words = {
      waiting: desk.isOnline() ? "waiting" : "waiting for a connection",
      sending: `sending, ${Math.round((item.progress ?? 0) * 100)}%`,
      failed: "not sent",
    }[item.state];
    desk.redraw();
    desk.events.emit("photos");
  }

  function tick() {
    clearTimeout(timer);
    const next = list().find(
      ({ state, notBefore }) =>
        state === "waiting" && (notBefore ?? 0) <= Date.now(),
    );
    const isFull = active().length >= AT_ONCE;
    const wait = lastStart + APART - Date.now();

    if (!desk.isOnline() || desk.isBlocked() || isFull) return;
    if (next && wait <= 0) {
      lastStart = Date.now();
      send(next);
    }
    if (list().some(({ state }) => state === "waiting"))
      timer = setTimeout(tick, Math.max(wait, 250));
  }

  async function send(item) {
    update(item, { state: "sending", progress: 0 });
    try {
      item.blob ??= await shrink(item);
      const form = new FormData();
      form.append("image", item.blob, item.fileName);
      const answer = await desk.server.upload(desk.urls.photos, form, {
        onprogress: (progress) => update(item, { progress }),
      });
      finish(item, answer);
    } catch (error) {
      fail(item, error);
    }
    tick();
  }

  function finish(item, { card, stories = [] }) {
    desk.cards.set(`photo:${card.id}`, card);
    desk.photoStories.set(card.id, stories);
    desk.unblock();
    finished.set(item.id, card);
    items.delete(item.id);
    settle();
    desk.redraw();
    desk.events.emit("photos");
    if (!items.size) {
      if (batch)
        desk.say(
          count(
            batch,
            "The photo is sent.",
            `{n} of ${batch} photos are sent.`,
          ),
        );
      batch = 0;
    }
  }

  function fail(item, error) {
    if (error.kind === "refused" || error.kind === "broken")
      return giveUp(item, error.text, true);
    if (["offline", "signed_out", "challenge"].includes(error.kind)) {
      desk.block(error.kind);
      return update(item, { state: "waiting" });
    }
    item.tries += 1;
    if (item.tries <= WAITS.length)
      return update(item, {
        state: "waiting",
        notBefore: Date.now() + WAITS[item.tries - 1],
      });
    giveUp(item, `${item.name} was not sent. It is kept on this ${device}.`);
  }

  function giveUp(item, reason, isRefused = false) {
    update(item, { state: "failed", reason, isRefused });
    const failed = list().filter(({ state }) => state === "failed");
    if (!list().some(({ state }) => state !== "failed"))
      desk.say(
        failed.length === 1
          ? `${failed[0].name} was not sent.`
          : `${failed.length} photos were not sent.`,
      );
  }

  function settle() {
    const { view } = desk.editor;
    const { doc, tr } = view.state;

    doc.forEach((node, position) => {
      if (node.type.name !== "pictures") return;
      node.forEach((photo, offset) => {
        const card = finished.get(photo.attrs.upload);
        if (!card) return;
        const at = position + 1 + offset;
        tr.setNodeAttribute(at, "photo", card.id);
        tr.setNodeAttribute(at, "upload", null);
        if (!photo.attrs.alt && card.alt)
          tr.setNodeAttribute(at, "alt", card.alt);
      });
    });
    const main = finished.get(doc.attrs.photo_upload);
    if (main) {
      tr.setDocAttribute("photo", main.id);
      tr.setDocAttribute("photo_upload", null);
      if (!doc.attrs.photo_alt && main.alt)
        tr.setDocAttribute("photo_alt", main.alt);
    }
    if (tr.docChanged) view.dispatch(tr.setMeta("addToHistory", false));
  }

  async function add(files) {
    const added = [];

    for (const file of files) {
      const item = await open(file).catch((reason) => {
        desk.notice({ key: `file-${file.name}`, text: reason });
        return null;
      });
      if (item) added.push(item);
    }
    for (const item of added) items.set(item.id, item);
    batch += added.length;
    for (const item of added) update(item, { state: "waiting" });
    setTimeout(tick);
    return added;
  }

  function reserve({ name, open: read }) {
    const id = newId();
    const item = { id, name, tries: 0, state: "waiting", notBefore: Infinity };

    items.set(id, item);
    batch += 1;
    read()
      .then(open)
      .then((opened) => {
        update(item, { ...opened, id, name, notBefore: 0 });
        tick();
      })
      .catch((reason) => giveUp(item, String(reason), true));
    return id;
  }

  const describeLater = new Map();

  async function sendDescription(id) {
    const values = changed.get(id);
    if (!values) return null;
    if (desk.isBlocked()) {
      setTimeout(() => sendDescription(id), WAITS[0]);
      return null;
    }
    changed.delete(id);
    try {
      const { card } = await desk.server.post(
        `${desk.urls.photos}${id}/`,
        values,
      );
      desk.cards.set(`photo:${id}`, card);
      desk.redraw();
      desk.events.emit("photo-card", { id });
      desk.askReview();
      return null;
    } catch (error) {
      if (error.kind === "refused")
        desk.events.emit("photo-card", { id, values, text: error.text });
      else {
        changed.set(id, { ...values, ...changed.get(id) });
        if (["offline", "signed_out", "challenge"].includes(error.kind))
          desk.block(error.kind);
        setTimeout(() => sendDescription(id), WAITS[0]);
      }
      return null;
    }
  }

  function describe(id, values, { isTyped = false } = {}) {
    const key = `photo:${id}`;

    changed.set(id, { ...changed.get(id), ...values });
    desk.cards.set(key, { ...desk.cards.get(key), ...values });
    desk.redraw();
    if (!describeLater.has(id))
      describeLater.set(
        id,
        debounce(() => sendDescription(id), 900),
      );
    if (isTyped) describeLater.get(id)();
    else {
      describeLater.get(id).cancel();
      sendDescription(id);
    }
  }

  async function turn(id) {
    const { card } = await desk.server.post(`${desk.urls.photos}${id}/turn/`);

    desk.cards.set(`photo:${id}`, card);
    desk.redraw();
    desk.events.emit("photo-card", { id });
  }

  async function takeOfPiece(productImage) {
    const { card } = await desk.server.post(desk.urls.photos, {
      product_image: productImage,
    });

    desk.cards.set(`photo:${card.id}`, card);
    return card;
  }

  return {
    add,
    describe,
    reserve,
    settle,
    takeOfPiece,
    tick,
    turn,
    whatIsMissing,
    get: (id) => (id ? (items.get(id) ?? null) : null),
    retry(id) {
      const item = items.get(id);
      if (!item) return;
      item.tries = 0;
      item.notBefore = 0;
      update(item, { state: "waiting" });
      tick();
    },
    countWaiting: () =>
      listUsed().filter(({ state }) => state !== "failed").length,
    countOpen: () => listUsed().length + changed.size,
  };
}

const newId = () =>
  `u${Date.now().toString(36)}${Math.random().toString(36).slice(2, 7)}`;

async function open(file) {
  if (!PICTURE.test(file.type || file.name))
    throw `${file.name} is not a photo. Choose a JPEG, PNG or HEIC file.`;
  const preview = URL.createObjectURL(file);
  const image = h("img", { src: preview });

  try {
    await image.decode();
  } catch {
    URL.revokeObjectURL(preview);
    throw file.size > LARGEST_FILE
      ? `${file.name} is over 12 MB, and this browser cannot make it smaller. Save it as JPEG and choose it again.`
      : `${file.name} cannot be opened. Save it as JPEG or PNG and choose it again.`;
  }
  const { naturalWidth: width, naturalHeight: height } = image;
  if (width < SMALLEST) {
    URL.revokeObjectURL(preview);
    throw `${file.name} is ${width} px wide. That is too small to show. Choose a larger copy.`;
  }
  return {
    id: newId(),
    file,
    fileName: file.name,
    name: file.name,
    preview,
    image,
    width,
    height,
    tries: 0,
    state: "waiting",
  };
}

async function shrink(item) {
  const { file, image, width, height } = item;
  const scale = Math.min(1, LONGEST / Math.max(width, height));

  if (scale === 1 && SENT_AS_IS.has(file.type) && file.size <= FINE_FILE)
    return file;
  const canvas = h("canvas", {
    width: Math.round(width * scale),
    height: Math.round(height * scale),
  });
  const context = canvas.getContext("2d");

  context.fillStyle = "#fff";
  context.fillRect(0, 0, canvas.width, canvas.height);
  context.imageSmoothingQuality = "high";
  context.drawImage(image, 0, 0, canvas.width, canvas.height);
  item.fileName = `${file.name.replace(/\.\w+$/, "")}.jpg`;
  const blob = await new Promise((resolve) =>
    canvas.toBlob(resolve, "image/jpeg", QUALITY),
  );

  canvas.width = 0;
  if (!blob) return file;
  return blob;
}
