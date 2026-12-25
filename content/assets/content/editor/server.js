const TIMEOUT = 30000;

class Refusal extends Error {
  constructor(kind, { code = "", text = "", problems = [] } = {}) {
    super(text || kind);
    this.kind = kind;
    this.code = code;
    this.text = text;
    this.problems = problems;
  }
}

/** Asks the shop, and tells a refusal from a shop that cannot be reached. */
export function createServer(stateUrl) {
  let csrf = "";

  const withQuery = (url, query) => {
    const values = Object.entries(query).filter(([, value]) => value != null);
    return values.length ? `${url}?${new URLSearchParams(values)}` : url;
  };

  function read(status, answer, headers) {
    if (headers("cf-mitigated") === "challenge") throw new Refusal("challenge");
    if (status >= 200 && status < 300 && answer) return answer;
    const known = { code: answer?.error, ...answer };
    if (status === 403 || (status >= 200 && status < 300))
      throw new Refusal(answer?.error ? "signed_out" : "stale");
    if (status === 409) throw new Refusal("refused", known);
    if (status === 400) throw new Refusal("broken", known);
    if (status === 404) throw new Refusal("missing", known);
    throw new Refusal("silent");
  }

  async function send(url, options, signal, timeout) {
    const control = new AbortController();
    const timer = setTimeout(() => control.abort("late"), timeout);
    const stop = () => control.abort("stopped");

    signal?.addEventListener("abort", stop);
    try {
      const response = await fetch(url, {
        credentials: "same-origin",
        cache: "no-store",
        ...options,
        signal: control.signal,
      });
      const answer = await response.json().catch(() => null);
      return read(response.status, answer, (name) =>
        response.headers.get(name),
      );
    } catch (error) {
      if (error instanceof Refusal) throw error;
      if (signal?.aborted) throw new Refusal("stopped");
      throw new Refusal(navigator.onLine ? "silent" : "offline");
    } finally {
      clearTimeout(timer);
      signal?.removeEventListener("abort", stop);
    }
  }

  async function withToken(run) {
    try {
      return await run();
    } catch (error) {
      if (error.kind !== "stale") throw error;
      await get(stateUrl);
      return run().catch((second) => {
        throw second.kind === "stale" ? new Refusal("signed_out") : second;
      });
    }
  }

  async function get(url, query = {}, { signal } = {}) {
    const answer = await send(withQuery(url, query), {}, signal, TIMEOUT).catch(
      (error) => {
        throw error.kind === "stale" ? new Refusal("signed_out") : error;
      },
    );

    if (answer.csrf) csrf = answer.csrf;
    return answer;
  }

  function post(url, data = {}, { signal, keepalive, timeout = TIMEOUT } = {}) {
    const body = JSON.stringify(data);

    return withToken(() =>
      send(
        url,
        {
          method: "POST",
          headers: { "Content-Type": "application/json", "X-CSRFToken": csrf },
          body,
          keepalive,
        },
        signal,
        timeout,
      ),
    ).then((answer) => {
      if (answer.csrf) csrf = answer.csrf;
      return answer;
    });
  }

  function upload(url, form, { signal, onprogress }) {
    const once = () =>
      new Promise((resolve, reject) => {
        const request = new XMLHttpRequest();

        request.open("POST", url);
        request.setRequestHeader("X-CSRFToken", csrf);
        request.upload.onprogress = ({ loaded, total }) =>
          onprogress?.(total ? loaded / total : 0);
        request.onload = () => {
          let answer = null;
          try {
            answer = JSON.parse(request.responseText);
          } catch {
            answer = null;
          }
          try {
            resolve(
              read(request.status, answer, (name) =>
                request.getResponseHeader(name),
              ),
            );
          } catch (error) {
            reject(error);
          }
        };
        request.onerror = () =>
          reject(new Refusal(navigator.onLine ? "silent" : "offline"));
        request.onabort = () => reject(new Refusal("stopped"));
        signal?.addEventListener("abort", () => request.abort());
        request.send(form);
      });

    return withToken(once);
  }

  return { get, post, upload };
}
