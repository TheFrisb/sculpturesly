<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/images/logo-dark.svg">
  <img src="docs/images/logo-light.svg" width="360" align="right" alt="The name sculpturesly with a red fox lying on its letters">
</picture>
<img src="shop/static/shop/favicon.svg" width="96" alt="The Sculpturesly logo: a red fox whose body and tail form the letter S">

# Sculpturesly

An online store for sculpture and decorative objects in bronze, iron and glass, live at **[sculpturesly.com](https://sculpturesly.com/)**. Django renders every page on the server, and HTMX swaps the parts that change.

## Screenshots

### Desktop

<p align="center">
  <img src="docs/images/desktop-home.webp" width="100%" alt="The home page, with a bronze fairy in a forest as its opening photo">
  <br><sub>Home page</sub>
</p>

<table>
  <tr>
    <td width="50%"><img src="docs/images/desktop-category.webp" width="100%" alt="The Sculptures page, with a photo for each subcategory, the filters and the pieces"></td>
    <td width="50%"><img src="docs/images/desktop-category-garden.webp" width="100%" alt="The Garden page, with fountains, furniture and planters as subcategories"></td>
  </tr>
  <tr>
    <td align="center"><sub>Category page: Sculptures</sub></td>
    <td align="center"><sub>Category page: Garden</sub></td>
  </tr>
  <tr>
    <td width="50%"><img src="docs/images/desktop-product.webp" width="100%" alt="A product page with a large photo, the price, the measurements and the add to cart button"></td>
    <td width="50%"><img src="docs/images/desktop-checkout.webp" width="100%" alt="The checkout, with the contact and delivery form beside the order summary"></td>
  </tr>
  <tr>
    <td align="center"><sub>Product page</sub></td>
    <td align="center"><sub>Checkout</sub></td>
  </tr>
</table>

### Mobile

<table>
  <tr>
    <td width="25%"><img src="docs/images/mobile-home.webp" width="100%" alt="The home page on a phone"></td>
    <td width="25%"><img src="docs/images/mobile-menu.webp" width="100%" alt="The menu on a phone, with a photo for each category"></td>
    <td width="25%"><img src="docs/images/mobile-category.webp" width="100%" alt="The Sculptures page on a phone, with the pieces in two columns"></td>
    <td width="25%"><img src="docs/images/mobile-filters.webp" width="100%" alt="The filters on a phone: price, size, colour, subject, material and style"></td>
  </tr>
  <tr>
    <td align="center"><sub>Home page</sub></td>
    <td align="center"><sub>Menu</sub></td>
    <td align="center"><sub>Category page</sub></td>
    <td align="center"><sub>Filters</sub></td>
  </tr>
  <tr>
    <td width="25%"><img src="docs/images/mobile-subcategory.webp" width="100%" alt="The Bird sculptures page on a phone"></td>
    <td width="25%"><img src="docs/images/mobile-product.webp" width="100%" alt="A product page on a phone, with the price and the add to cart button fixed at the bottom"></td>
    <td width="25%"><img src="docs/images/mobile-cart.webp" width="100%" alt="The cart on a phone, just after a piece was added"></td>
    <td width="25%"><img src="docs/images/mobile-checkout.webp" width="100%" alt="The checkout on a phone, with the total fixed at the bottom"></td>
  </tr>
  <tr>
    <td align="center"><sub>Subcategory page</sub></td>
    <td align="center"><sub>Product page</sub></td>
    <td align="center"><sub>Cart</sub></td>
    <td align="center"><sub>Checkout</sub></td>
  </tr>
</table>

### Speed

<p align="center">
  <img src="docs/images/pagespeed.png" width="75%" alt="The PageSpeed Insights mobile report, with 100 for performance, accessibility, best practices and SEO">
  <br><sub>PageSpeed Insights on mobile: 100 in all four scores</sub>
</p>

## Highlights

- **Built to be reused.** Twenty-one Django apps in fixed layers on PostgreSQL, with the business rules kept apart from the pages that show them.
- **Pluggable providers.** Payments, email, AI text and image upscaling each sit behind a small interface, with stand-ins that run in development without any keys.
- **A full Stripe checkout and order lifecycle.** A card form on the checkout page, refunds and disputes, and one place where a payment changes status, so a repeated or late webhook changes nothing.
- **Automated catalogue ingestion.** XML supplier feeds are imported and reviewed, photos are enlarged with a PyTorch upscaler, and a language model writes SEO product copy from each photo, files the piece under a category and filters, and tags it.
- **100/100 on PageSpeed for mobile.** Server-rendered pages, responsive AVIF and WebP images, minified esbuild and Tailwind bundles, and third-party scripts deferred until the page has loaded.

## Architecture

Domain apps (`catalog`, `cart`, `orders`, `payments` and others) hold models and business rules and have no pages. Presentation apps (`shop`, `checkout`, `blog`) hold the views, forms and templates. Every app has the same files: `models.py` for the schema, `services.py` for writes that carry business rules, `selectors.py` for computed reads, `tasks.py` for background work and `providers/` for adapters to outside systems. An app imports only from the layers below it, so a view calls a service and a service never sees a request.

```mermaid
flowchart LR
    subgraph store["Imports point down only"]
        direction TB
        pages["Pages: views, forms, templates<br/>shop · checkout · blog · accounts"]
        selling["reviews · payments · orders"]
        buying["analytics · cart · shipping · discounts"]
        catalogue["transfer · ai · content · suppliers · catalog · accounts"]
        messages["newsletter · mailer · notifications"]
        common["common: shared helpers"]
        pages --> selling --> buying --> catalogue --> messages --> common
    end
    outside["Stripe · Postmark · PostHog<br/>Discord · supplier feeds<br/>AI models"]
    store -. "providers/ and feeds/" .-> outside
```

The full table of layers and the role of each file are in [docs/architecture.md](docs/architecture.md).

## Stack

Django 6 · Python 3.13 · PostgreSQL 18 · Redis and huey · HTMX 4 · Tailwind CSS 4 · esbuild · Stripe · Postmark · PostHog · Cloudflare Turnstile · nginx and gunicorn

## Run locally

Needs Docker, [uv](https://docs.astral.sh/uv/) and Node.

```sh
make setup-dev                      # Postgres and Redis in Docker, Python packages, .env, migrations
npm install && make watch           # build CSS and JS, rebuild on change
uv run python manage.py runserver
```

To try the checkout without a Stripe account, set `PAYMENT_PROVIDER=payments.providers.dummy.DummyProvider` in `.env`. Filling the catalogue and every other setting are covered in [docs/setup.md](docs/setup.md).

## Documentation

- [Setup](docs/setup.md): running the store in development, and the settings for payments, email, logs and background tasks.
- [Operations](docs/operations.md): reviewing supplier items, enlarging photos, writing product copy, and moving content to and from production.
- [Architecture](docs/architecture.md): the apps, the layers, the role of each file and the coding guidelines.
- [Flows](docs/flows.md): how each part works, from the cart and the purchase to search, accounts, analytics and the admin.
- [Front end](docs/frontend.md): the rules for styles, JavaScript and HTMX.

The config files for the production server (nginx, systemd, PostgreSQL, Redis and backups) are in `deploy/`.
