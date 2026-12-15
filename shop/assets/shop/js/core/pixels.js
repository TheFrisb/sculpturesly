import { allows } from "./consent.js";

const META_SCRIPT = "https://connect.facebook.net/en_US/fbevents.js";
const TIKTOK_SCRIPT = "https://analytics.tiktok.com/i18n/pixel/events.js";
const PINTEREST_SCRIPT = "https://s.pinimg.com/ct/core.js";
const TIKTOK_METHODS = [
  "page",
  "track",
  "identify",
  "instances",
  "debug",
  "on",
  "off",
  "once",
  "ready",
  "alias",
  "group",
  "enableCookie",
  "disableCookie",
  "holdConsent",
  "revokeConsent",
  "grantConsent",
];
const COOKIE_PREFIXES = [
  "_fbp",
  "_fbc",
  "_ttp",
  "ttclid",
  "ttcsid",
  "_tt_enable_cookie",
  "_epik",
  "_derived_epik",
  "_pin_unauth",
];

export function reportConversions() {
  const config = readJson("pixels-config");
  if (!config) return;
  const conversion = readJson("conversion");
  let allowed = false;
  let loaded = false;
  const waiting = [];

  const send = (event) => {
    if (config.meta) sendMeta(event);
    if (config.tiktok) sendTiktok(event);
    if (config.pinterest) sendPinterest(event);
  };

  const start = () => {
    if (!allowed) return;
    if (loaded) {
      window.fbq?.("consent", "grant");
      window.ttq?.grantConsent();
      return;
    }
    loaded = true;
    if (config.meta) loadMeta(config.meta, config.match);
    if (config.tiktok) loadTiktok(config.tiktok, config.match);
    if (config.pinterest) loadPinterest(config.pinterest, config.match);
    if (conversion) send(conversion);
    for (const tracked of waiting.splice(0)) send(tracked);
  };

  const stop = () => {
    if (loaded) {
      window.fbq?.("consent", "revoke");
      window.ttq?.revokeConsent();
    }
    waiting.length = 0;
    forgetCookies();
  };

  const sync = () => {
    const now = allows(config.purpose);
    if (now !== allowed) {
      allowed = now;
      if (allowed) whenIdle(start);
      else stop();
    } else if (!allowed) {
      forgetCookies();
    }
  };

  document.addEventListener("ads:track", (event) => {
    sync();
    if (!allowed) return;
    const events = event.detail.events ?? [];
    if (!loaded) {
      waiting.push(...events);
      return;
    }
    for (const tracked of events) send(tracked);
  });
  document.addEventListener("consent:change", sync);
  document.addEventListener("visibilitychange", () => {
    if (document.visibilityState === "visible") sync();
  });
  window.addEventListener("pageshow", sync);
  sync();
}

function readJson(id) {
  const element = document.getElementById(id);
  return element ? JSON.parse(element.textContent) : null;
}

function whenIdle(run) {
  const schedule = () =>
    window.requestIdleCallback
      ? requestIdleCallback(run, { timeout: 2000 })
      : setTimeout(run, 1);
  if (document.readyState === "complete") schedule();
  else window.addEventListener("load", schedule, { once: true });
}

function inject(source) {
  const script = document.createElement("script");
  script.async = true;
  script.src = source;
  document.head.append(script);
}

function loadMeta(id, match) {
  const fbq = function (...args) {
    if (fbq.callMethod) fbq.callMethod(...args);
    else fbq.queue.push(args);
  };
  fbq.push = fbq;
  fbq.loaded = true;
  fbq.version = "2.0";
  fbq.queue = [];
  window.fbq = fbq;
  window._fbq = fbq;
  inject(META_SCRIPT);
  fbq(
    "init",
    id,
    match ? { em: match.email, external_id: match.external_id } : {},
  );
  fbq("track", "PageView");
}

function loadTiktok(id, match) {
  const ttq = [];
  window.TiktokAnalyticsObject = "ttq";
  window.ttq = ttq;
  ttq.methods = TIKTOK_METHODS;
  ttq.setAndDefer = (target, method) => {
    target[method] = (...args) => target.push([method, ...args]);
  };
  for (const method of ttq.methods) ttq.setAndDefer(ttq, method);
  ttq.instance = (name) => {
    const instance = ttq._i[name] || [];
    for (const method of ttq.methods) ttq.setAndDefer(instance, method);
    return instance;
  };
  ttq.load = (name, options) => {
    ttq._i = ttq._i || {};
    ttq._i[name] = [];
    ttq._i[name]._u = TIKTOK_SCRIPT;
    ttq._t = ttq._t || {};
    ttq._t[name] = Date.now();
    ttq._o = ttq._o || {};
    ttq._o[name] = options || {};
    inject(`${TIKTOK_SCRIPT}?sdkid=${name}&lib=ttq`);
  };
  ttq.load(id);
  if (match) {
    ttq.identify({ email: match.email, external_id: match.external_id });
  }
  ttq.page();
}

function loadPinterest(id, match) {
  const pintrk = (...args) => pintrk.queue.push(args);
  pintrk.queue = [];
  pintrk.version = "3.0";
  window.pintrk = pintrk;
  inject(PINTEREST_SCRIPT);
  pintrk(
    "load",
    id,
    match ? { em: match.email, external_id: match.external_id } : {},
  );
  pintrk("page");
}

function sendMeta(event) {
  const parameters = {};
  if (event.contents.length) {
    parameters.content_type = "product";
    parameters.content_ids = event.contents.map((item) => item.id);
    parameters.contents = event.contents.map((item) => ({
      id: item.id,
      quantity: item.quantity,
      item_price: item.price,
    }));
    parameters.num_items = event.contents.reduce(
      (count, item) => count + item.quantity,
      0,
    );
  }
  if (event.value !== null) {
    parameters.value = event.value;
    parameters.currency = event.currency;
  }
  window.fbq("track", event.meta, parameters, { eventID: event.id });
}

function sendTiktok(event) {
  const parameters = {};
  if (event.contents.length) {
    parameters.content_type = "product";
    parameters.contents = event.contents.map((item) => ({
      content_id: item.id,
      content_type: "product",
      content_name: item.name,
      price: item.price,
      quantity: item.quantity,
    }));
  }
  if (event.value !== null) {
    parameters.value = event.value;
    parameters.currency = event.currency;
  }
  window.ttq.track(event.tiktok, parameters, { event_id: event.id });
}

function sendPinterest(event) {
  const parameters = { event_id: event.id };
  if (event.contents.length) {
    parameters.line_items = event.contents.map((item) => ({
      product_id: item.id,
      product_name: item.name,
      product_price: item.price,
      product_quantity: item.quantity,
    }));
    parameters.order_quantity = event.contents.reduce(
      (count, item) => count + item.quantity,
      0,
    );
  }
  if (event.value !== null) {
    parameters.value = event.value;
    parameters.currency = event.currency;
  }
  window.pintrk("track", event.pinterest, parameters);
}

function forgetCookies() {
  const labels = location.hostname.split(".");
  const scopes = [
    "",
    ...labels.map((_, index) => `; Domain=.${labels.slice(index).join(".")}`),
  ];
  const names = document.cookie
    .split("; ")
    .map((entry) => entry.split("=")[0])
    .filter((name) =>
      COOKIE_PREFIXES.some((prefix) => name.startsWith(prefix)),
    );
  for (const name of names) {
    for (const scope of scopes) {
      document.cookie = `${name}=; Path=/; Max-Age=0${scope}`;
    }
  }
}
