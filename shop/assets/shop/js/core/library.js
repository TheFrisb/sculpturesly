const TIMEOUT = 20000;
const libraries = new Map();

export function loadLibrary(url, name) {
  if (!libraries.has(url)) libraries.set(url, request(url, name));
  return libraries.get(url);
}

async function request(url, name) {
  const script = document.createElement("script");
  let timer = 0;

  try {
    await new Promise((resolve, reject) => {
      script.addEventListener("load", resolve, { once: true });
      script.addEventListener(
        "error",
        () => reject(new Error(`${name} did not load.`)),
        { once: true },
      );
      timer = setTimeout(
        () => reject(new Error(`${name} took too long to load.`)),
        TIMEOUT,
      );
      script.async = true;
      script.src = url;
      document.head.append(script);
    });
    if (!window[name]) throw new Error(`${name} did not start.`);
    return window[name];
  } catch (error) {
    script.remove();
    libraries.delete(url);
    throw error;
  } finally {
    clearTimeout(timer);
  }
}
