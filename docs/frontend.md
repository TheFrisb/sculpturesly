# Front end

Pages are rendered on the server. HTMX swaps parts of them, and JavaScript only adds what the browser lacks, such as opening a drawer or locking the scroll. Prices, counts and lists always come from the server. Buying works without JavaScript: every form that changes the cart carries `method`, `action` and the CSRF token besides its `hx-post`.

`base.html` asks the browser to prefetch product and category pages on hover. A prefetched page sends no server copy of its ad event, since the visitor may never open it; the browser copy still fires once it is shown.

## Styles

Tailwind CSS 4, set up in `shop/assets/shop/css/app.css`: the `@theme` block holds the design tokens and `@layer components` the shared classes.

- Use the tokens. Templates hold no hex or `oklch()` colours, and no arbitrary value such as `text-[0.6875rem]` for something a token names. A colour or size that two components share becomes a token, with a one-line comment saying what it is for.
- Shades are tokens as well: `prose`, `line-strong`, `inverse-line`, `inverse-muted-foreground`, `inverse-wash` and `scrim`. Do not rebuild them with an opacity modifier such as `border-foreground/20`.
- A component is its base class plus modifiers, as in `btn btn-lg btn-action`:

| Class | For |
|---|---|
| `btn` | Every button and link that looks like one. Tone: `btn-action` (the gold call to action), `btn-primary`, `btn-light`, `btn-outline`, `btn-destructive`. Size: `btn-sm`, `btn-lg` and `btn-xl`; the last two are the serif bars. |
| `bar-item` | Anything clickable on a dark bar. `bar-cell` adds the header cell layout, `bar-item-action` the gold fill, `bar-tab` the light current tab. |
| `tab` | A cell of a segmented control on a light page. |
| `link` | A text link. `link-quiet` underlines on hover only, `link-inverse` is for dark sections, `link-destructive` for removing. `link-draw` is the animated underline, with `link-draw-inverse` on dark sections. |
| `eyebrow` | Small caps labels. Colour comes from a text utility. |
| `label`, `input`, `input-line`, `hint`, `field-error`, `check` | Form parts. `input-line` is the underlined field on dark and coloured bands. |
| `chip` | Small bordered choices, with `chip-sm` and `chip-inverse`. |
| `choice` | A radio or checkbox as a bordered card: the class goes on the `<label>` around the input (the contact page's topics). |
| `panel`, `notice` | A white bordered box; a message with a coloured left edge (`notice-warning`, `notice-destructive`). |

- The class holds its states: hover, disabled (`disabled` or `aria-disabled="true"`), loading (inside a form that HTMX is submitting) and current (`aria-current`). Do not write them again where the class is used.
- The pointer cursor is global too: every enabled `<button>`, `[role="button"]`, `<select>` and `<summary>` has it from the base layer, and a link has it from the browser. Write `cursor-pointer` only on something else that is clicked, such as a `<label>` around a checkbox. A clickable element without a component class still needs a hover state of its own.
- The focus ring is global: bronze on light surfaces, gold inside `bg-inverse`. An element flush with an edge adds `focus-visible:-outline-offset-2` and nothing else.
- Layout goes beside the class as utilities (`btn btn-primary mt-8 w-full`). A utility always wins over a class from the components layer, also over its hover and focus rules. That is why the `link` family, `link-draw` aside, is defined with `@utility` instead: its hover colour has to win over a text colour on the same element.
- HTML emails cannot use the stylesheet. Their inline hex values are the same tokens; change both together.

## JavaScript

Sources are in `shop/assets/shop/js/`, bundled by esbuild from `app.js`.

| Folder | Holds |
|---|---|
| `core/` | `mount.js`, the component registry; `events.js`, with `delegate`, `emit` and `onRequestFailure`; `page-lock.js`, the scroll lock; `fields.js`, the field error messages that `components/validate.js` shows; `notice.js`, which puts a message in a notice and moves the focus there; `storage.js`, lists in the browser's storage and cookies, read without ever throwing; `idle.js`, which runs work once the page has loaded and the browser is idle; `library.js`, which loads an outside script once and gives up after 20 seconds; `consent.js`, the visitor's answer in the `consent` cookie; `analytics.js` and `pixels.js`, which report events to PostHog and the ad platforms. |
| `components/` | One behaviour per file. |

- A component is `export function rooms(element, { signal })`, registered in `app.js` with the selector it mounts on: `register("[data-rooms]", rooms)`.
- `mount` runs a component once for each matching element, on page load and after every HTMX swap, and aborts `signal` when the element leaves the page. Pass `{ signal }` to every listener on `document`, `window` or a media query, so the listener goes with the element.
- Find elements by `data-*` attributes, never by class. Keep state in `data-*` or ARIA attributes, such as `data-open` and `aria-expanded`, and style it with Tailwind variants.
- Lock the page with `lockPage(owner, { inert, signal })` and `unlockPage(owner)`. Never set `overflow` or `inert` on the page directly. With `inert`, everything outside the owner becomes inert, at every level, so a sheet inside the page (the phone filters) is as modal as a drawer. A morph swap drops the `inert` it set inside the swapped region, so call `lockPage` again after one, as `filters.js` does.
- **Saved pieces**: `components/saved.js` keeps two lists of product ids in `localStorage`: `saved-pieces` (the Save button on a product page, up to 50) and `viewed-pieces` (each product page opened, the last 12). The Save button shows the outline heart, and the filled red one (`heart-filled`, `text-saved`) while the piece is saved; the click that saves sets `data-pop` for one swell of the heart. The header's Saved link counts the first; `saved/` asks the server for both lists' cards, so prices and stock are current. Nothing leaves the browser except those ids on that request.
- **Hero slider**: `components/hero.js` runs only when the home page has more than one hero. The first slide is plain HTML with `fetchpriority="high"`; each later one waits in a `<template data-hero-template>`, so its photos are not fetched while the page loads. After `load` and an idle moment the script puts the slides in, decodes the next photo before each fade, and moves `data-active` from slide to slide. It plays every `data-hero-delay` milliseconds and stops for the pause button, the mouse over it, keyboard focus inside it, a hidden tab, the hero off screen and reduced motion; `data-playing` on the section says it is running and fills the current dot. Only `opacity` and `scale` animate and every slide fills the same box, so the slider adds no layout shift and no larger first paint.
- **Reveal on scroll**: `components/reveal.js` fades in a `[data-reveal]` element as it scrolls into view. What is already on screen when the page opens is shown at once, without the fade.
- **Photo viewer**: `components/viewer.js` builds each slide from the gallery photo's own `<picture>`, so it loads the AVIF or WebP rendition the screen needs, never the original. A click, double tap, pinch or the Zoom button zooms up to 4×, the arrow keys pan while zoomed, and the slide's `sizes` grows with the zoom so the browser fetches a wider rendition.
- **Content-Security-Policy**: pages carry a report-only policy, `SECURE_CSP_REPORT_ONLY` in settings, so the browser's console names what it would block and nothing is blocked yet. An inline `<script>` takes `nonce="{{ csp_nonce }}"`, and a script loaded from a new outside host has to be listed under `script-src`. Move the policy to `SECURE_CSP` once the console stays quiet on the home, product, checkout and account pages with every pixel on.
- **Field errors**: `core/fields.js` puts `aria-invalid` on the input, or for a group of radios on their `[data-field]`, which then holds the one `[data-error]` of the group (the contact page's topics).
- **A request that fails**: `components/failure.js` shows the notice at the end of `base.html` when a request made by a link, a button, a form, a field or the Saved page's lists got no usable answer, because the visitor is offline, it took too long, or the server refused or failed. The next click or keystroke hides it. A component that reports the failure in its own place, as the cart drawer, the checkout, the account pages and the Saved page before its first load do, calls `event.stopPropagation()`, so only one message shows. A request the visitor did not ask for fails in silence: the cart's refresh after the Back button, the thank-you page's poll and the search panel while typing. What stands in a `[data-notices]` element stays usable while the page is locked.
- Components talk through DOM events, not through each other's variables. The server can send one too: see `cart:open` below.

## HTMX

HTMX 4 is copied to `static_build/vendor/htmx.js` by `npm run vendor`.

- Attributes are not inherited: write `hx-target:inherited` on a parent that sets it for its children.
- A region HTMX swaps is a `{% partialdef %}` returned through `render_page`. A view that serves several picks one with `fragment_target(request)`.
- Swap a region that holds form controls or open panels with `innerMorph`, so focus and scroll stay. The region's own element, such as `#listing` or `#cart`, is never replaced; the partial holds what is inside it. An attribute the browser sets, such as `open`, must be listed under `morphIgnore` in `base.html`, or the morph removes it. A morph leaves a ticked box ticked; `components/filters.js` shows how to follow the server.
- A second region in the same response is an `<hx-partial hx-target="…">`. A single element that lives elsewhere on the page, such as the header's cart button, travels in the response with `hx-swap-oob`; a page without that element ignores it.
- A view tells the page that something happened with the `HX-Trigger` header, aimed at `body` so the event arrives even when the clicked element was swapped away: `cart:change` after every change to the cart, `cart:open` to open the drawer, set with `common.htmx.add_trigger`. Listen in a component, or in a template with `hx-trigger="cart:change from:body"`.
- A 4xx or 5xx response is never swapped in (`noSwap` in `base.html`). Show a broken business rule in a 200 response; a failed request is told by the shared notice, or by a component of its own (see "A request that fails" above).
- Do not put `hx-disable` on a button whose `disabled` the server renders: HTMX enables it again after the request. Drop double clicks with `hx-sync="…:drop"`.
- A link that swaps a region is a plain `<a href>` under an `hx-boost:inherited="true"` parent, so it works without JavaScript. Do not boost a parent that also holds links to other pages.
- The view sends the URL to show with `HX-Push-Url` or `HX-Replace-Url`.
- Event names are colon-separated, such as `htmx:after:swap`. A GET started by an element inside a form does not send the form's fields; add `hx-include="closest form"`.
- Before a POST from a form, htmx runs `reportValidity()` on the form and on every field it pulls in with `hx-include`, and silently sends nothing when one fails. A form that includes a required field of another form, as the checkout's discount box includes `#shipping_country`, needs `novalidate`.
