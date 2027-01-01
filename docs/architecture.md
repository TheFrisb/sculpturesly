# Architecture

How the code is split into apps, which app may import which, and what each file in an app holds.

## Structure

- **Domain apps** (`catalog`, `tagging`, `suppliers`, `content`, `shipping`, `discounts`, `discovery`, `cart`, `orders`, `quotes`, `payments`, `reviews`, `newsletter`, `mailer`, `notifications`, `analytics`, `ai`, `transfer`): models, services, selectors, tasks and admin. No page views.
- **Presentation apps** (`shop`, `checkout`, `blog`): views, forms, URLs, templates and assets.
- **`accounts`**: both. Users and addresses are domain code; the sign-in and account pages are its views, forms and templates.
- **`common`**: code shared by several apps, such as base models, money helpers, the country list, the search query helpers, the HTMX render helper, reading a visitor's address and query parameters, the slugs that change, Postgres advisory locks, the admin mixins that keep rows read-only and the icon sprite.
- **`config`**: settings and root URLs.

## Layers

An app's models, services, selectors and tasks import only from apps on a lower row.

| Apps | Owns |
|---|---|
| `shop`, `checkout`, `blog`, `accounts` views | Pages: storefront and cart drawer, checkout, the Journal and the addresses of its writing screen, sign-in and account. |
| `reviews` | Review invites after an order ships, buyers' reviews and their moderation, a product's published reviews. |
| `payments` | Starting a payment and handling provider webhooks. |
| `quotes` | Delivery prices on request: asking, answering, the cart that carries the agreed prices to the checkout, and the reminders. |
| `orders` | Placing an order from a cart, payment and fulfillment status, canceling, reopening checkout, the unpaid-order sweep. |
| `analytics` | Visitor statistics and ad measurement: the events sent to PostHog and the ad platforms, the campaign and consent of a visit, the pixels' settings and the product feeds. |
| `cart` | Cart lines, the checkout email, addresses and note, `get_cart_summary`, the one place a cart is priced, and `get_cart_totals`, which adds delivery. |
| `discovery` | Finding a piece: which pieces belong to a collection and how many are in stock, the filters of a list, the menu, the links between pages, the season, what a search opens, and what ties the stories of the Journal to pieces and their pages, with the nightly check of the stories. |
| `shipping`, `discounts` | Delivery quotes per supplier; voucher checks, the discount amount and the newsletter's welcome code. |
| `transfer` | Moving work between installations: the bundle of a supplier item's decision and its product's copy, photos and tags, applying a pushed bundle, the token-guarded endpoints, and pulling production's content to a development machine. |
| `ai` | Work a model does on the catalogue: enlarging product photos through an upscale provider, and, through a text provider, writing a product's copy from its photo, filing it again under a category and filter values, and tagging it. |
| `content` | What editors write: the home page's hero slides, piece in focus, selected pieces, room photos, pairs with their votes and Good company, a product's story, the making and care of a material, and the Journal: its topics, its stories with their drafts, versions and photos, the pieces without the ground of their photo, and the pictures of a story for other sites. |
| `suppliers` | Supplier items and their review, stock, allocation plans and feed imports. |
| `tagging` | Tags on products for the owner's own use, given by a model or by hand: merging them, and turning one into a filter value or a collection. Nothing on the storefront reads them. |
| `catalog`, `accounts` | Products and variants, the tree of categories, the filters with their values, collections with their rules, the words of the search, and the search index; users and addresses. |
| `newsletter` | Newsletter sign-ups and back-in-stock alerts: confirming, leaving, sending an alert, and the nightly sweep of unconfirmed addresses. |
| `mailer` | The outbound email log, its queued delivery, and the bounces and spam complaints the provider reports. |
| `notifications` | The messages to Discord: store events, the morning summary and logged errors. Its `selectors.py` says which payments need a refund, for the summary and the payments admin alike. |
| `common` | Shared helpers. |

`admin.py` may import models from any app for its inlines, and a management command may import from any app. `analytics` and `notifications` report what happened in other apps, so they also import models, and only models, from apps above them: `analytics` those of `orders`, `notifications` those of every app it reports on. A string foreign key may point upward (`VoucherUse.order`); any other Python import may not.

## Files in an app

A file that is still empty marks where that logic goes.

| File | Holds |
|---|---|
| `models.py` | Schema and constraints. No business logic. |
| `services.py` | Writes that carry business rules: keyword-only functions that take and return model instances and raise the app's named exceptions. |
| `exceptions.py` | One `BusinessError` subclass per business rule, each with a fixed `code` and `message`. |
| `selectors.py`, `selectors/` | Computed reads such as totals, quotes and plans, returned as frozen dataclasses. A listing the caller paginates is returned as an unevaluated queryset. |
| `tasks.py` | Thin `<service>_task(id)` wrappers, enqueued with `enqueue_on_commit`. A sweep that runs on a schedule is a huey `db_periodic_task` instead. |
| `providers/`, `feeds/` | Adapters to an outside system: `base.py` defines the interface, `__init__.py` returns the configured one, every other module is one implementation. |
| `forms.py` | Shape and type checks on submitted data. Presentation apps and `accounts` only. |
| `views.py`, `views/` | Read input, call a service or selector, render. |
| `testing.py` | Factories and fakes that the tests of several apps share, such as `catalog.testing.make_product`. |

A plain listing query stays inline in its view; it needs no selector.

Besides `admin.py` and the `analytics` app, six files in domain apps touch HTTP:

- `cart/session.py` finds the cart for a request: the signed-in user's cart, or the guest cart whose token is in the session. `shop` and `checkout` both need it and may not import each other.
- `shipping/session.py` finds the country a visitor most likely wants delivery to, and keeps the one chosen at checkout in the session. `shop` and `checkout` both need it.
- `quotes/session.py` keeps the quotes asked for in this browser, and says whether a quote is the visitor's own. `shop`, `checkout` and `accounts` need it.
- `payments/views.py` is the provider webhook endpoint: verify the signature, store the `WebhookEvent`, queue a task, return 200. No HTML.
- `mailer/views.py` is the email provider's webhook endpoint: check the secret, mark the bounced or complained-about email, take a lost address off the newsletter list, return 200. It is the one place `mailer` reaches up to `newsletter`. No HTML.
- `transfer/views.py` holds the push endpoints: check the token, read the body, call a `transfer` service, answer in JSON. No HTML. `transfer/remote.py` is the client that calls them. `transfer/pull.py` runs the programs behind a pull (`ssh`, `rsync`, `pg_restore`) and swaps the databases; what it prints is up to the `pull_content` command.

`analytics` works on requests and responses throughout: `middleware.py` and `campaigns.py` keep a visit's campaign in the session, `context_processors.py` gives templates the PostHog and pixel settings, `events.py` and `pixels.py` add events to a page or a response, and `views.py` serves the product feeds as CSV and takes the consent banner's `landing/` post. No HTML.

## Addresses that change

The slug of a page is its name or title through `slugify`, with a number after it when another page has or had that slug. The admin fills it in for a new page. It does not follow a later change of the name by itself: change the slug as well, in the admin or in the seed file. The categories that are switched off keep their old slugs.

A page whose slug can change keeps its former ones, and each leads to the page for good (301). `common/slugs.py` does this for every kind of page:

| Function | Use |
|---|---|
| `remember_slug(row=…, old_slug=…)` | After saving a new slug, in the same transaction. |
| `find_by_slug(rows=…, slug=…)` | The page that has a slug, or had it. Also before making a page with a slug from outside, such as a seed file's. |
| `find_moved(rows=…, slug=…)` | Only the page that had it. |
| `list_redirects(model=…)` | The slugs that are taken because they lead somewhere. |
| `get_present_slugs(model=…, slugs=…)` | Slugs from outside with each former one replaced, such as the categories of a filter in an address. |

`rows` is a queryset, so a view passes only what a visitor may open. The redirects are in one table per app, `catalog.SlugRedirect` and `content.JournalRedirect`, each with a foreign key per kind of page. To give another kind of page this:

1. Add a nullable foreign key with `related_name="old_slugs"` to the table of its app, and its name to the `targets` of `slug_redirect_constraints`. An app without a table gets one that extends `common.models.SlugRedirectModel`, listed in `transfer.selectors.CONTENT_MODELS`.
2. Put `common.admin.SlugRedirectMixin` on its admin. A form of its own extends `common.forms.SlugRedirectForm`.
3. In its view, look it up with `find_by_slug`, and when the page's slug is not the one asked for, answer with `common.seo.moved_permanently`.

The seed files of the categories and the collections name the former slugs of a page themselves (`former_slugs`, see [setup.md](setup.md)): `common.commands.find_seeded_page` finds the page and `rename_seeded_page` gives it the new slug.

Nothing watches the models: code that writes a slug calls `remember_slug` itself, and a slug changed with `queryset.update()` is lost. A filter value has no redirect table: when its slug changes, name the former one in `FORMER_VALUES` of `shop/views/listing.py`, so that an address that filters by it still does.

## Guidelines

- Business logic goes in `services.py` as plain keyword-only functions. Views stay thin: read input, call a service or selector, render.
- Services never take `request`. Views never apply business rules or compute totals.
- Forms check shape and type; services check business rules.
- A broken business rule raises a named exception from the app's `exceptions.py`, such as `QuantityUnavailableError(available=2, variant=variant)`. They subclass `common.exceptions.BusinessError`, which is a `ValidationError`, so forms and the admin handle them unchanged. Catch the named class for one case, `BusinessError` for any.
- Prices and totals come from `get_cart_summary` and `get_cart_totals` on the server, never from the browser.
- Calls to outside systems such as Stripe or an email provider run outside database transactions; queue them with `enqueue_on_commit`.
- A JSON call to an outside service goes through `common.http.post_json`, which raises `OutboundError` with `is_transient`: a timeout, a broken connection, a rate limit or a server error may pass and is tried again; any other refusal is not.
- Keep `services.py` one file until it is hard to navigate, then make it a `services/` package split by flow and re-export from `__init__.py`. The same goes for `selectors.py`: `discovery/selectors/` is one, and `content` has both.
- A page of pieces is a category, a collection or an index page. Read its pieces with `discovery.selectors.get_page_list`, and get its address and its link from `get_page_url` and `get_page_link`, because a collection can open another page than its own.
- Presentation apps import from domain apps, never the other way round, and not from each other.
- Use function views. A page that HTMX also updates in place returns its fragment through `render_page`.
- A fragment used by one page is a `{% partialdef %}` in that page's template; one used by several goes in `templates/<app>/partials/`. One that several apps need lives in the domain app it is about (`orders/partials/totals.html`) or in `common/partials/` (`field.html` for a labelled text field with its hint and error, `tile.html` for a piece's small photo in a row).
- Icons are symbols in `common/static/common/icons.svg`, used with `{% icon "name" %}`.
- Template filters live where their subject does: `money` and `without_article` in `common` (`{% load formats %}`), the ones that describe a piece, such as `variant_specs`, `specs` and `names`, in `catalog` (`{% load pieces %}`). `{% load shop %}` gives a storefront template all of them plus its own; a domain app's template, such as an order email, loads the first two and never `shop`. An email's repeated parts are in `mailer` (`{% load emails %}`): `facts` for the ruled row under the title, `note` for the small print, and `mailer/partials/`.
- An uploaded photo is an `image_field()` with a `Renditions` attribute beside it, which keeps AVIF, WebP and JPEG copies; templates render it with `common/partials/picture.html`. A model whose copies are made by a task names the field that says so, `Renditions(…, ready="is_ready")`, and its photo shows as the uploaded file until then.
- A product photo is a cut-out on a plain background unless `is_styled` is set. Cut-outs sit padded on a muted tile; styled photos fill their tile, and a product that has any shows only those in its gallery. On the product page `common.images.get_outline` finds the piece in the smallest copy of a cut-out, so that the piece fills the stage of the gallery whatever white its photo has around it and however faint a shadow under it. All photos of the piece show there, styled or not.
- The six help and legal pages are listed in `HELP_PAGES` (`shop/copy/help.py`), which gives each its title, its description and its line in the links at the foot of the others, and are rendered by `shop.views.help.render_help`. The questions are data in `help.py`; terms, privacy and cookies are data in `shop/copy/legal.py`, each with the date it last changed, and share `shop/layouts/legal.html` and `partials/help_section.html`: a section has an `id` that links point at, a `title`, an `opener`, and may add `paragraphs`, `rows` (a `term` and a `text`), `points` or a list of its own. Delivery and Returns stand in their templates. In the data `[words](target)` is a link to a web address or a route name, `**words**` are bold and `{mail}` is the shop's email address (the `help_text` filter). Each outside company is a constant at the top of `legal.py` that links its name to its own privacy page; name a new one the same way. The pages say what the code does: after a change to a cookie, a retention period, a sweep or an outside service, update them and their date. They stay in git, so the version that applied on an order's date can be found.
- An email address is stored in lowercase: pass it through `common.emails.normalize_email` where it is written (`User.email`, `Order.email`, `OutboundEmail.to`, subscribers, vouchers) and where it is looked up, and match it exactly so the column's index serves the query. An admin form that edits one sets `formfield_overrides = NORMALIZED_EMAILS` (`common/forms.py`).
- A fact the code acts on later is a column, not the text of an event: why an order was canceled is `Order.cancel_reason`, and when its cart was given back is `Order.cart_restored_at`. The timeline's messages are for people.
- URL paths use full words: `product/`, `category/`.
- No code comments, except the line that says what a CSS token is for; public functions get a short Google-style docstring.
- Run `make format` before committing; change formatting rules in the project settings, not in your editor.
