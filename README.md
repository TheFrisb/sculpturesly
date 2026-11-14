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

## Structure

- **Domain apps** (`catalog`, `cart`, `orders`, `payments`, `shipping`, `suppliers`, `discounts`, `accounts`, `mailer`): models, services, selectors, tasks and admin. No views.
- **Presentation apps** (`shop`): views, URLs, templates and assets.
- **`common`**: code shared by several apps, such as base models, money helpers, the HTMX render helper and the icon sprite.
- **`config`**: settings and root URLs.

## Guidelines

- Business logic goes in `services.py` as plain keyword-only functions. Views stay thin: read input, call a service or selector, render.
- Presentation apps import from domain apps, never the other way round, and not from each other.
- Use function views. A page that HTMX also updates in place returns its fragment through `render_page`.
- A fragment used by one page is a `{% partialdef %}` in that page's template; one used by several goes in `templates/<app>/partials/`.
- Icons are symbols in `common/static/common/icons.svg`, used with `{% icon "name" %}`.
- URL paths use full words: `product/`, `category/`.
- No code comments; public functions get a short Google-style docstring.
- Run `make format` before committing.
