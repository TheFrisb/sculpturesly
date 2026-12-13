const components = [];
const instances = new Set();

export function register(selector, setup) {
  components.push({ selector, setup, elements: new WeakSet() });
}

export function mount(root = document.body) {
  for (const instance of instances) {
    if (instance.element.isConnected) continue;
    instance.controller.abort();
    instances.delete(instance);
  }
  for (const component of components) {
    for (const element of matching(root, component.selector)) {
      if (component.elements.has(element)) continue;
      const controller = new AbortController();
      component.elements.add(element);
      instances.add({ element, controller });
      try {
        component.setup(element, { signal: controller.signal });
      } catch (error) {
        reportError(error);
      }
    }
  }
}

function matching(root, selector) {
  const found = [...root.querySelectorAll(selector)];
  return root.matches(selector) ? [root, ...found] : found;
}
