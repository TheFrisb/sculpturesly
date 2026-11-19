# Ecommerce

A server-rendered online store: Django, PostgreSQL, HTMX and Tailwind CSS.

## Setup

Needs Docker, [uv](https://docs.astral.sh/uv/) and Node.

```sh
make setup-dev      # start the database, install Python deps, create .env, migrate
npm install
make watch          # build CSS and JS, rebuild on change
uv run python manage.py runserver
```

Other commands: `make format`, `make build`, `make down`.

## Formatting

`make format` formats the whole project. Each formatter is a project dependency and reads its settings from the repo, so editors and the command line give the same result.

| Files | Formatter | Settings |
| --- | --- | --- |
| Python | ruff | `[tool.ruff]` in `pyproject.toml` |
| Django templates | djLint | `[tool.djlint]` in `pyproject.toml` |
| JavaScript | Prettier | `.prettierrc` |

Templates use 4 spaces; JavaScript uses Prettier's defaults. djLint exits with an error when it rewrites a file, which stops `make format` before Prettier; run it again until it passes.

## Structure

- **Domain apps** (`catalog`, `suppliers`, `shipping`, `discounts`, `cart`, `orders`, `payments`, `mailer`): models, services, selectors, tasks and admin. No page views.
- **Presentation apps** (`shop`, `checkout`): views, forms, URLs, templates and assets.
- **`accounts`**: both. Users and addresses are domain code; the sign-in and account pages are its views, forms and templates.
- **`common`**: code shared by several apps, such as base models, money helpers, the HTMX render helper and the icon sprite.
- **`config`**: settings and root URLs.

### Layers

An app's models, services, selectors and tasks import only from apps on a lower row.

| Apps | Owns |
|---|---|
| `shop`, `checkout`, `accounts` views | Pages: storefront and cart drawer, checkout, sign-in and account. |
| `payments` | Starting a payment and handling provider webhooks. |
| `orders` | Placing an order from a cart, payment and fulfillment status, canceling, the unpaid-order sweep. |
| `cart` | Cart lines and `get_cart_summary`, the one place a cart is priced. |
| `shipping`, `discounts` | Delivery quotes per supplier; voucher checks and the discount amount. |
| `suppliers` | Stock, allocation plans and feed imports. |
| `catalog`, `accounts` | Products and variants; users and addresses. |
| `mailer` | The outbound email log and its queued delivery. |
| `common` | Shared helpers. |

`admin.py` may import models from any app for its inlines. A string foreign key may point upward (`VoucherUse.order`); a Python import may not.

### Files in an app

A file that is still empty marks where that logic goes.

| File | Holds |
|---|---|
| `models.py` | Schema and constraints. No business logic. |
| `services.py` | Writes that carry business rules: keyword-only functions that take and return model instances and raise the app's named exceptions. |
| `exceptions.py` | One `BusinessError` subclass per business rule, each with a fixed `code` and `message`. |
| `selectors.py` | Computed reads such as totals, quotes and plans, returned as frozen dataclasses. |
| `tasks.py` | Thin `<service>_task(id)` wrappers, enqueued with `enqueue_on_commit`. |
| `providers/`, `feeds/` | Adapters to an outside system: `base.py` defines the interface, `__init__.py` returns the configured one, every other module is one implementation. |
| `forms.py` | Shape and type checks on submitted data. Presentation apps and `accounts` only. |
| `views.py`, `views/` | Read input, call a service or selector, render. |

A plain listing query stays inline in its view; it needs no selector.

Two files in domain apps touch HTTP:

- `cart/session.py` finds the cart for a request: the signed-in user's cart, or the guest cart whose token is in the session. `shop` and `checkout` both need it and may not import each other.
- `payments/views.py` is the provider webhook endpoint: verify the signature, store the `WebhookEvent`, queue a task, return 200. No HTML.

### Purchase flow

1. **Cart**: a `shop` view validates the POST with a form, finds the cart, calls a cart service and renders the drawer from `get_cart_summary`. Routes: `cart/` (drawer), `cart/add/`, `cart/line/<pk>/` (quantity, 0 removes). Every template can read the lazy `cart_summary`.
2. **Order**: the `checkout` view calls `place_order`, which in one transaction prices the cart again with its stock rows locked, reserves the stock, writes the order with its lines and fulfillments, records the voucher use and deletes the cart.
3. **Payment**: the view then starts the payment through the provider, outside that transaction, and redirects to the hosted payment page.
4. **Confirmation**: the webhook task marks the order paid. An order left unpaid is canceled by a sweep, which releases its stock.

## Guidelines

- Business logic goes in `services.py` as plain keyword-only functions. Views stay thin: read input, call a service or selector, render.
- Services never take `request`. Views never apply business rules or compute totals.
- Forms check shape and type; services check business rules.
- A broken business rule raises a named exception from the app's `exceptions.py`, such as `QuantityUnavailableError(available=2, variant=variant)`. They subclass `common.exceptions.BusinessError`, which is a `ValidationError`, so forms and the admin handle them unchanged. Catch the named class for one case, `BusinessError` for any.
- Prices and totals come from `get_cart_summary` on the server, never from the browser.
- Calls to outside systems such as Stripe or an email provider run outside database transactions; queue them with `enqueue_on_commit`.
- Keep `services.py` one file until it is hard to navigate, then make it a `services/` package split by flow and re-export from `__init__.py`.
- Presentation apps import from domain apps, never the other way round, and not from each other.
- Use function views. A page that HTMX also updates in place returns its fragment through `render_page`.
- A fragment used by one page is a `{% partialdef %}` in that page's template; one used by several goes in `templates/<app>/partials/`.
- Icons are symbols in `common/static/common/icons.svg`, used with `{% icon "name" %}`.
- URL paths use full words: `product/`, `category/`.
- No code comments; public functions get a short Google-style docstring.
- Run `make format` before committing; change formatting rules in the project settings, not in your editor.
