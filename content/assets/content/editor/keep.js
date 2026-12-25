const PREFIX = "journal-story:";
const CLOSING = 1500;

const randomName = () =>
  `${Date.now().toString(36)}${Math.random().toString(36).slice(2, 12)}`;

/** Keeps a copy of the text in the browser until the shop has it. */
export function createKeep(id) {
  const prefix = `${PREFIX}${id}:`;
  let name = randomName();
  let isAble = true;

  const hold = () =>
    navigator.locks
      ?.request(prefix + name, () => new Promise(() => {}))
      .catch(() => {});

  function write(version, story) {
    try {
      localStorage.setItem(
        prefix + name,
        `{"at":${Date.now()},"version":${version},"data":${story}}`,
      );
      isAble = true;
    } catch {
      isAble = false;
    }
    return isAble;
  }

  function clear(owner = name) {
    try {
      localStorage.removeItem(prefix + owner);
    } catch {
      isAble = false;
    }
  }

  function test() {
    try {
      localStorage.setItem(`${PREFIX}test`, "1");
      localStorage.removeItem(`${PREFIX}test`);
    } catch {
      isAble = false;
    }
    return isAble;
  }

  async function findLost() {
    if (!test()) return [];
    const lost = await readLost();

    if (lost.length || !listKeys().length) return lost;
    await new Promise((resolve) => setTimeout(resolve, CLOSING));
    return readLost();
  }

  const listKeys = () =>
    Object.keys(localStorage).filter(
      (key) => key.startsWith(prefix) && key !== prefix + name,
    );

  async function readLost() {
    const locks = (await navigator.locks?.query().catch(() => null))?.held;
    const open = new Set((locks ?? []).map((lock) => lock.name));
    const lost = [];

    for (const key of listKeys()) {
      if (open.has(key)) continue;
      const owner = key.slice(prefix.length);
      try {
        const copy = JSON.parse(localStorage.getItem(key));
        if (copy.data.body) lost.push({ owner, ...copy });
      } catch {
        clear(owner);
      }
    }
    return lost.sort((one, other) => other.at - one.at);
  }

  function adopt(owner) {
    name = owner;
    hold();
  }

  hold();
  return {
    write,
    clear,
    findLost,
    adopt,
    get name() {
      return name;
    },
    get isAble() {
      return isAble;
    },
  };
}
