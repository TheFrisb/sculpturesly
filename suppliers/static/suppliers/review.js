(() => {
  const BEHIND = 5;
  const AHEAD = 12;
  const REFILL = 15;
  const WORDS = {
    accepted: "Accepted",
    rejected: "Rejected",
    undecided: "Put back",
  };
  const root = document.querySelector("[data-review]");
  if (!root) return;

  const find = (name) => root.querySelector(`[data-${name}]`);
  const money = new Intl.NumberFormat("en-IE", {
    style: "currency",
    currency: "EUR",
  });
  const items = [];
  const history = [];
  let index = 0;
  let left = 0;
  let decided = 0;
  let loading = false;
  let complete = false;
  let sending = Promise.resolve();

  const count = () => {
    find("left").textContent = left.toLocaleString("en");
    find("decided").textContent = decided.toLocaleString("en");
    const share = decided / Math.max(decided + left, 1);
    find("meter").style.width = `${share * 100}%`;
  };

  const tally = (before, after) => {
    const change = (after !== "undecided") - (before !== "undecided");
    decided += change;
    left -= change;
    count();
  };

  const say = (status, text, undo = false) => {
    const last = find("last");
    last.dataset.status = status;
    last.textContent = `${text} `;
    if (!undo) return;
    const button = document.createElement("button");
    button.type = "button";
    button.textContent = "Undo";
    button.addEventListener("click", back);
    last.append(button);
  };

  const strip = () => {
    const first = Math.max(index - BEHIND, 0);
    const cells = items.slice(first, index + AHEAD).map((item, offset) => {
      const cell = document.createElement("button");
      cell.type = "button";
      cell.title = `${item.sku} ${item.name}`;
      cell.dataset.status = item.status;
      cell.toggleAttribute("data-failed", Boolean(item.failed));
      cell.setAttribute("aria-current", String(first + offset === index));
      cell.addEventListener("click", () => show(first + offset));
      if (item.photo) {
        const image = document.createElement("img");
        image.alt = "";
        image.referrerPolicy = "no-referrer";
        image.src = item.photo;
        cell.append(image);
      }
      return cell;
    });
    find("strip").replaceChildren(...cells);
  };

  const show = (position) => {
    index = Math.min(Math.max(position, 0), items.length);
    const item = items[index];
    find("item").hidden = !item;
    find("empty").hidden = Boolean(item) || !complete;
    for (const button of root.querySelectorAll("[data-undo]")) {
      button.disabled = !history.length;
    }
    strip();
    if (items.length - index < REFILL) load();
    if (!item) return;
    find("photo").hidden = !item.photo;
    find("no-photo").hidden = Boolean(item.photo);
    if (item.photo) find("photo").src = item.photo;
    find("open").hidden = !item.photo;
    find("open").href = item.photo;
    find("sku").textContent = item.sku;
    find("sku").href = item.url;
    find("feed").textContent = item.feed || "No feed";
    find("name").textContent = item.name;
    find("price").textContent = item.price ? money.format(item.price) : "–";
    find("cost").textContent = money.format(item.cost);
    find("size").textContent = item.size || "–";
    find("weight").textContent = item.weight || "–";
    find("stock").textContent = item.quantity
      ? `${item.quantity} in stock`
      : "Out of stock";
    find("product").hidden = !item.product_url;
    find("product").href = item.product_url;
    for (const button of root.querySelectorAll("[data-decide]")) {
      button.setAttribute(
        "aria-pressed",
        String(button.dataset.decide === item.status),
      );
    }
  };

  const load = async () => {
    if (loading || complete) return;
    loading = true;
    const url = new URL(root.dataset.queueUrl, location.href);
    const last = items.at(-1);
    if (last) {
      url.searchParams.set("after_sku", last.sku);
      url.searchParams.set("after_id", last.id);
    }
    try {
      const response = await fetch(url, { credentials: "same-origin" });
      if (!response.ok) throw new Error(String(response.status));
      const data = await response.json();
      if (!last) left = data.left;
      complete = !data.items.length;
      items.push(...data.items);
      count();
    } catch {
      say("failed", "Could not load the next items. Reload the page.");
      return;
    } finally {
      loading = false;
    }
    show(index);
  };

  const save = (item, status, before) => {
    sending = sending.then(async () => {
      const body = new FormData();
      body.set("id", item.id);
      body.set("status", status);
      let reason = "the server gave no usable answer. Reload the page.";
      try {
        const response = await fetch(root.dataset.decideUrl, {
          method: "POST",
          body,
          credentials: "same-origin",
          keepalive: true,
          headers: { "X-CSRFToken": root.dataset.csrf },
        });
        const data = await response.json();
        if (response.ok) {
          Object.assign(item, data, { failed: false });
          if (items[index] === item) show(index);
          return;
        }
        reason = data.error;
      } catch {}
      tally(item.status, before);
      item.status = before;
      item.failed = true;
      const entry = history.findLast((past) => past.item === item);
      if (entry) history.splice(history.indexOf(entry), 1);
      show(index);
      say("failed", `${item.sku} was not saved: ${reason}`);
    });
  };

  const decide = (status) => {
    const item = items[index];
    if (!item) return;
    if (item.status !== status) {
      history.push({ item, before: item.status });
      tally(item.status, status);
      save(item, status, item.status);
      item.status = status;
      say(status, `${WORDS[status]} ${item.sku} · ${item.name}`, true);
    }
    show(index + 1);
  };

  function back() {
    const entry = history.pop();
    if (!entry) return;
    const { item, before } = entry;
    tally(item.status, before);
    save(item, before, item.status);
    item.status = before;
    say(before, `${WORDS[before]} ${item.sku} · ${item.name}`);
    show(items.indexOf(item));
  }

  const keys = {
    a: () => decide("accepted"),
    r: () => decide("rejected"),
    s: () => show(index + 1),
    z: back,
    o: () => items[index]?.photo && window.open(items[index].photo, "_blank"),
    ArrowRight: () => show(index + 1),
    ArrowLeft: () => show(index - 1),
  };

  document.addEventListener("keydown", (event) => {
    if (event.ctrlKey || event.metaKey || event.altKey || event.repeat) return;
    if (event.target.closest("select, input, textarea")) return;
    const action =
      keys[event.key.length === 1 ? event.key.toLowerCase() : event.key];
    if (!action) return;
    event.preventDefault();
    action();
  });

  root.addEventListener("click", (event) => {
    const button = event.target.closest("button");
    if (!button) return;
    if (button.dataset.decide) decide(button.dataset.decide);
    else if ("skip" in button.dataset) show(index + 1);
    else if ("undo" in button.dataset) back();
    button.blur();
  });

  find("filters").addEventListener("change", (event) =>
    event.currentTarget.submit(),
  );

  load();
})();
