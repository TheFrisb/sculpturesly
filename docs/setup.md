# Setup

How to run the store on a development machine, and the settings for payments, email, logs and background tasks.

Needs Docker, [uv](https://docs.astral.sh/uv/) and Node.

```sh
make setup-dev      # start the database and Redis, install Python deps, create .env, migrate
npm install
make watch          # build CSS and JS, rebuild on change
uv run python manage.py runserver
```

Other commands: `make format`, `make check-format`, `make build`, `make up`, `make down`, `make clean-volumes` (deletes the local database and Redis data), `make worker` (see [Background tasks](#background-tasks)), `make upscale` and `make upscale-renditions` (see [Image upscaling](operations.md#image-upscaling)), `make describe` (see [Product copy](operations.md#product-copy)), `make push` (see [Pushing to production](operations.md#pushing-to-production)), `make pull` (see [Pulling from production](operations.md#pulling-from-production)).

The debug toolbar shows on pages opened from this machine (127.0.0.1) while `DEBUG` and `DJANGO_DEBUG_TOOLBAR_ENABLED` are on, and skips media files (`common/toolbar.py`). It is always off in a test run. Its Profiling panel, off until ticked, does not work with a threaded server: while using it, run `uv run python manage.py runserver --nothreading`, or the panel is often empty and page requests that overlap answer 500.

Production: `deploy/` has the config files for an Ubuntu 26.04 server behind Cloudflare.

To work with production's catalogue, pages and photos, set `TRANSFER_SSH_HOST` in `.env` and run `make pull` (see [Pulling from production](operations.md#pulling-from-production)).

To start without production: make a product type, a supplier and its feed with `create_product_type`, `create_supplier` and `create_supplier_feed`, which ask for each value (`seed_shipping_rates` needs the supplier to be named `Baakman`). Import the feed, accept the pieces the pages show (`catalog/seed/pieces.json`) and write their copy with `make describe` (see [Supplier items](operations.md#supplier-items) and [Product copy](operations.md#product-copy)), because a product without a description is not published.

These commands then fill the storefront, in this order. They only add what is missing, so they can be run again, with two exceptions: `seed_catalog` publishes again any of its pieces that was taken off the shop, with its own name, category and attribute values, and `seed_collections` leaves the pieces that its file names out of collections again.

```sh
uv run python manage.py seed_catalog    # themes with their subcategories, filters with their values, and the pieces the pages show
uv run python manage.py seed_shipping_rates  # the supplier's parcel rates per country; pieces over 30 kg become freight-only
uv run python manage.py seed_collections  # the collections with their rules, and the index pages; a gift must go as a parcel
uv run python manage.py seed_search_words  # the words that visitors use, and what each opens
uv run python manage.py seed_home       # the home page content
uv run python manage.py seed_product    # the written parts of one product page and the bronze craft
uv run python manage.py seed_journal    # the topics of the Journal and nine sample stories; seed_topics for the topics alone
uv run python manage.py generateimages  # image renditions for photos saved before a rendition was added
uv run python manage.py update_search_vectors  # the search index of every product; run it last
```

The tree and the filters are written in `catalog/seed/structure.json`: the themes with their subcategories, the filterable attributes with their values, the filing rules of all of them (see [Product copy](operations.md#product-copy)), and what is retired. After a change to that file, run `seed_catalog` with one or more of its options, here and on production. All of it happens or none:

- `--update` brings what exists to the file: a category's name, heading, title for search engines, noun, description, rule, its line on a phone, its line and link label in the menus, the filter that its pictures set, parent and place among its siblings; a filter's name, type, rule and place; a value's name, group, rule and place. A text the file leaves out stays, as do slugs, photos and notes, and nothing is deleted. The one slug that changes is that of a category whose row lists it among its `former_slugs`.
- `--retire-categories` switches off the categories listed as retired. Their pieces stay filed there, out of every category page, until they are filed again (see [Filing again](operations.md#filing-again)). It refuses while a category that stays is still under one of them, and names the slides of the home page that lead to one of them.
- `--retire-values` takes the values listed as retired off the pieces that have them and deletes them, then deletes a retired filter that has no value left. A category or value the file does not name stays as it is.

The collections are written in `discovery/seed/collections.json` and the words of the search in `discovery/seed/search.json`; both name categories, filters and values by slug, so run `seed_catalog` first. After a change to one of them, run its command with `--update`, which brings the rows that exist to the file and leaves alone what the file does not name:

- `seed_collections --update` sets the texts, the place, the lines and the pinned pieces of a collection, and the texts of an index page with the collection that it lists. A text the file leaves out is emptied; slugs and photos stay, but for a slug among the `former_slugs` of its row. It then counts every page, as the worker does at night, and names the collections with too few pieces for the menus. A collection that was changed in the admin should be changed in the file too, or `--update` takes the change back.
- `seed_search_words --update` sets what an entry opens and its words in every language.

To change an address in `structure.json` or `collections.json`, write the new `slug` and add the old one to the row's `former_slugs`. The next `--update` then renames the page that exists, here and on production, and the old address redirects. Without the old slug in the file the command makes a second page.

On production, run `seed_catalog --update` first, then `seed_collections` and `seed_search_words`. The pieces follow with `make push ARGS="--unwritten"`, until it lists nothing as incomplete or kept (see [Pushing to production](operations.md#pushing-to-production)). An incomplete piece is in a category that production lacks: file it again here. A kept piece was edited on production, so repeating the push does not send it: look at the edit, then replace it with `make push ARGS="--sku ABC --force"`. Run the two retire options there after that: `--retire-values` changes every piece that has a retired value, and a push leaves alone a piece that changed on production. Afterwards run `update_search_vectors` and `count_pages`, so that the search and the menus follow the new filing at once.

## Payments

Payments go through Stripe's hosted Checkout page. Put a test secret key in `.env` as `STRIPE_SECRET_KEY`, then forward Stripe's events to the local server:

```sh
make stripe-listen    # prints whsec_…; put it in .env as STRIPE_WEBHOOK_SECRET and restart runserver
```

Pay with the test card `4242 4242 4242 4242`, any future date and any CVC. Without keys, set `PAYMENT_PROVIDER=payments.providers.dummy.DummyProvider`: every order is paid at once, and it only runs with `DEBUG` on.

In production, add a webhook endpoint in the Stripe Dashboard at `/payments/webhook/` for `checkout.session.completed`, `checkout.session.async_payment_succeeded`, `checkout.session.async_payment_failed`, `checkout.session.expired`, `charge.refunded`, `charge.dispute.created`, `charge.dispute.closed` and `refund.failed`, and use a restricted key (`rk_…`) with write access to Customers, Checkout Sessions and Coupons, read access to Payment Method Configurations, and none to Refunds. Keep delayed methods such as SEPA Direct Debit switched off: their money arrives days later, and until then the order holds its stock unpaid, because the sweep leaves an order alone while its payment is being processed.

The payment page is Stripe's hosted Checkout, which shows the methods switched on in the Dashboard (Settings, Payment methods); test and live mode are set apart. Apple Pay and Google Pay need no domain setup there: they show on devices and browsers that support them. The checkout, help and legal pages and the cart promise card, Apple Pay and Google Pay, so check the account after any change with `uv run python manage.py check_payment_methods`. It lists what the page offers and fails when one of those three is off or a delayed method is on (`payments.selectors.get_payment_method_check`). The sweeps under Background tasks must run in production: `payments.tasks.sync_due_payments_task` confirms payments whose webhook never came, then `orders.tasks.cancel_stale_orders_task` cancels the orders still unpaid.

**The card form on the checkout.** `PAYMENT_PROVIDER=payments.providers.stripe_elements.StripeElementsProvider` puts Stripe's Payment Element on the checkout page instead of sending the customer to Stripe's page: one "Pay" button places the order and charges it. It needs four things the hosted page does not:

- `STRIPE_PUBLISHABLE_KEY` in `.env` (`pk_test_…` or `pk_live_…`). The site starts without it, but the first page that needs the provider, the checkout or a webhook, fails with `ImproperlyConfigured` unless the key starts with `pk_`; `manage.py check --deploy` reports it before that (`payments.E004`).
- Four more events on the webhook endpoint: `payment_intent.succeeded`, `payment_intent.processing`, `payment_intent.canceled` and `payment_intent.payment_failed` (`make stripe-listen` already forwards them). Keep the eight above: refunds and disputes still arrive as `charge.*`, and hosted sessions opened before the switch still finish.
- A restricted key with write access to PaymentIntents and read access to Payment Method Domains, besides Customers and Payment Method Configurations. Checkout Sessions and Coupons are only needed while hosted sessions from before the switch are still open.
- The shop's domain registered under Settings, Payment method domains, in live mode and in each sandbox. Apple Pay and Google Pay show in the form only on a registered domain served over HTTPS, so they do not show on `localhost`; `check_payment_methods` reports them as missing until the domain is active.

`manage.py check --deploy` fails when the configured provider lacks a key: the dummy provider with `DEBUG` off (`payments.E001`), an empty `STRIPE_SECRET_KEY` (`E002`) or `STRIPE_WEBHOOK_SECRET` (`E003`), or a card form whose publishable key does not start with `pk_` (`E004`). `STORE_CURRENCY` must count in hundredths: amounts go to Stripe as cents, so the settings refuse a currency without decimals or with three, such as JPY or KWD, and nothing starts.

Both providers call themselves `stripe`, so customers, payments and the webhook endpoint are shared. Switching to the card form needs `PAYMENT_PROVIDER` alone: it still reads the hosted page's sessions. Switching back does not work that way, because the hosted provider cannot read a card-form payment: do it only when no card-form payment is pending or processing.

Refunds and disputes made in the Stripe Dashboard reach the store through those `charge.*` webhooks, so refund there rather than by hand in the admin:

- **Refunds**: `charge.refunded` moves the payment to refunded or partially refunded through `_apply_state`, for the same share of what was paid, and `orders.services.mark_order_refunded` records it on the order. A full refund cancels the parcels that have not left and releases their stock; the order is canceled when nothing had left. A partly refunded order can still ship. PostHog gets an `order_refunded` event with negative revenue, and Discord is told. A refund or dispute for a payment the store does not know, as when the paid event has not been applied yet, fails as `UnmatchedChargeError` and is tried again like any failed webhook.
- **A refund that fails**: now and then a bank cannot take a refund, and Stripe puts the money back on the store's balance days later (`refund.failed`). The store notes it on the payment and tells Discord and `STORE_INBOX_EMAIL` with the order's number; the order keeps showing as refunded, so return the money another way.
- **Disputes**: a dispute's created and closed events are noted on the payment and the order and posted to Discord, in red while it is open or lost and in grey once it is won, so a parcel can be held while the bank decides. A lost dispute counts as a full refund.
- **Admin**: payments, order lines and the order's amounts are read-only, and orders and parcels cannot be deleted, so every change goes through the services.

## Email

Every email is rendered, logged as an `OutboundEmail` and handed to the provider named by `EMAIL_PROVIDER`. One whose `body.html`, or a partial it includes, is missing goes out as text only, and the error is logged. The default, `mailer.providers.django_mail.DjangoMailProvider`, sends through Django's `EMAIL_BACKEND`, which prints to the console in development.

Production sends through Postmark's API: set `EMAIL_PROVIDER=mailer.providers.postmark.PostmarkProvider` and `POSTMARK_SERVER_TOKEN` (the server's API token; without it the system check `mailer.E001` fails). With `DEBUG` off, `mailer.E002` fails while emails would only be printed, written to a file or dropped, as when `EMAIL_PROVIDER` is missing from `.env`. The token `POSTMARK_API_TEST` makes Postmark check each email and deliver none. A failed system check stops `runserver`, the worker and a deploy (at `migrate`), but not gunicorn, which runs no checks: after editing `.env` by hand on the server, run `ecommerce-manage check`.

- **Domain**: add the sending domain in Postmark and publish the DKIM and Return-Path records it shows, plus a DMARC record. `DEFAULT_FROM_EMAIL` must be an address on that domain and may carry a name, as in `sculpturesly <orders@example.com>`.
- **Approval**: until Postmark approves the account, it delivers only to addresses on the sending domain.
- **Stream and tag**: emails go out on `POSTMARK_MESSAGE_STREAM`, the transactional stream `outbound` by default, tagged with the last part of their template name, such as `order_confirmation`, so Postmark's statistics split by kind.
- **Failures**: a refused email is stored as failed with Postmark's status and answer; the admin's "Send again" action queues it again, unless its text was erased since.
- **Bounces and spam complaints**: Postmark reports them to `/mailer/webhook/`. In the Postmark server's Webhooks settings add `https://<your domain>/mailer/webhook/` for the Bounce and Spam Complaint events, with Basic authentication: any user name and `POSTMARK_WEBHOOK_SECRET` as the password. While the secret is empty every webhook is refused. The email is marked as bounced or complained in the admin with Postmark's reason, and the Discord channel is told, without the recipient. When Postmark has stopped sending to the address (a hard bounce or a complaint), the address also leaves the newsletter list. A delayed delivery or an automatic reply changes nothing.

## Logs

The app writes `logs/app.log` and, for errors only, `logs/errors.log`. It never rotates them itself, because the web workers and the task consumer write to the same files; logrotate does it from outside, and the handlers reopen a file once it has been renamed.

In production, `deploy/logrotate.conf` is installed as `/etc/logrotate.d/ecommerce`; it expects the project in `/home/sammy/ecommerce`, run by the user `sammy`. It rotates weekly, or sooner past 50 MB, and keeps eight old files, all but the newest compressed. Check it with `logrotate --debug /etc/logrotate.d/ecommerce`.

In development, `make clean-logs` empties both files.

What a line means:

- **INFO** is a store event that went as intended: an order placed, paid, canceled, given back as a cart, shipped or delivered; a payment started, each change of its status and each refund; every Stripe webhook; an email sent; an account registered, signed in, confirmed, deleted, its password changed or reset, and a failed sign-in; a newsletter sign-up, confirmation and removal, and an export of the list with the staff account's id; a stock alert requested, confirmed and sent; a welcome code issued; a review invite sent, a review submitted, published or rejected, and an address that opted out of invites; a feed run with its counts, the variants it re-priced with the old and the new feed price, and the items it deactivated; supplier items decided, with the products deleted along with them, or pushed; pushed highlights with the rows that differed; the store's content dumped, pulled or a pull undone; a product published or unpublished; products marked as adult or not, or moved to another tier; a default variant changed; attribute values and tags taken off products, merged or deleted; an order the checkout refused, with the rule's code, or did not charge, with the reason.
- **WARNING** is something refused or failed that the app copes with or tries again: a webhook with a wrong signature or secret, a webhook for a payment the store does not have, a payment provider that could not be reached to check or close a payment, a payment for a canceled order, a bounced email, a failed feed run.
- **ERROR** needs a person, and also goes to Discord: an email the provider would not take, a payment of the wrong amount, a payment page that could not be opened, a task that failed or could not be queued, a report to PostHog or an ad platform given up on, an unpaid order that could not be canceled, a stock alert or review invite that could not be sent, an email sent without its HTML part, an order whose rows do not add up to its total (the payment page then shows the total as one line), a human check skipped because Cloudflare did not answer or rejects the key, an unhandled exception. The first two reach Discord as a message of their own, with links, in place of the plain error message.
- **Ids, not people**: a line names the order number, the user id, the email's id or the payment's token, never a name, an email address or a postal address. A provider's error text is logged as it came.
- **Tasks**: the per-task lines of huey and `django.tasks` are switched off; the service a task calls says what it did. A failed task is logged once, by huey, with its traceback and the note that names its ids, which `common.tasks.error_note` adds. The consumer's start and stop and each scheduled task's start are kept.
- **Requests**: `runserver` prints its request lines to the console only. In production nginx's access log has every request with its timings.
- **Adding one**: `logger = logging.getLogger(__name__)` in the module, one line once the work is done, with ids as `%s` arguments.

## Background tasks

Tasks use Django's `django.tasks` API with huey on Redis as the backend. While `TASKS_IMMEDIATE` is on (the default when `DEBUG` is on), each task runs inline as soon as it is queued, so development needs no worker. To run them the way production does, set `TASKS_IMMEDIATE=False` in `.env` and start the consumer:

```sh
make worker    # huey's consumer: 4 worker threads and the schedule
```

The consumer also runs the schedule:

| Task | Runs |
|---|---|
| `payments.tasks.sync_due_payments_task` | every 15 minutes, on the quarter hour |
| `payments.tasks.requeue_lost_webhooks_task` | every 15 minutes, 10 minutes after the sync |
| `orders.tasks.cancel_stale_orders_task` | every 15 minutes, 5 minutes after the sync |
| `suppliers.tasks.send_due_stock_alerts_task` | every 15 minutes, on the quarter hour |
| `common.tasks.clear_expired_sessions_task` | every night at 04:00 UTC |
| `quotes.tasks.follow_up_requests_task` | on working days at 06:00 UTC |
| `quotes.tasks.remind_buyers_task` | every day at 07:00 UTC |
| `quotes.tasks.delete_ended_quotes_task` | every night at 04:45 UTC |
| `newsletter.tasks.delete_unconfirmed_subscribers_task` | every night at 04:15 UTC, with stale stock alerts |
| `accounts.tasks.delete_unconfirmed_users_task` | every night at 04:20 UTC |
| `content.tasks.clear_stories_task` | every night at 04:20 UTC |
| `cart.tasks.delete_stale_guest_carts_task` | every night at 04:30 UTC |
| `payments.tasks.strip_old_webhook_payloads_task` | every night at 04:45 UTC |
| `mailer.tasks.erase_old_email_bodies_task` | every night at 05:00 UTC |
| `discovery.tasks.count_pages_task` | every night at 05:15 UTC |
| `discovery.tasks.keep_journal_task` | every night at 05:30 UTC |
| `content.tasks.keep_stories_ready_task` | every 10 minutes |
| `mailer.tasks.redeliver_due_emails_task` | every 10 minutes |
| `analytics.tasks.report_due_purchases_task` | every hour at :40 |
| `notifications.tasks.send_daily_summary_task` | every morning at 06:00 UTC |
| `suppliers.tasks.remind_stale_feeds_task` | every morning at 06:05 UTC |
| `reviews.tasks.send_due_review_invites_task` | every morning at 09:30 UTC |

- **Retention**: a guest cart untouched for `GUEST_CART_RETENTION_DAYS` (30) is deleted with the addresses typed into it; it has outlived the session that could reach it. A payment webhook's payload, which holds the customer's name, email and address, is blanked `WEBHOOK_PAYLOAD_RETENTION_DAYS` (30) after it arrived, once it has been processed; one that failed keeps its payload until "Process again" applies it.
- **Retries**: an email that failed for a passing reason (Postmark down, a timeout, a rate limit) is sent again after 1, 2, 4… minutes, up to 8 attempts in about two hours; one Postmark refused is not. `redeliver_due_emails_task` also sends an email still queued after 10 minutes, as when Redis was down as it was queued, unless it was made more than a day ago: such an email is marked failed instead, as is one that failed in a way the provider did not expect, and a person sends them again with the admin's "Send again" action. A task that could not be queued is logged by name, never with its arguments. `requeue_lost_webhooks_task` queues again a Stripe webhook stored in the last three days whose task never ran, and one whose processing failed, for its first hour, which gets it past a failure that passes, such as a database restart; after that hour it waits for a person (Admin, Webhook events, filter "error: not empty", action "Process again"). The PostHog order placed, purchase and refund events and each ad platform's Purchase event are retried the same way, each on its own, so a platform that is down holds up no other.

Photo downloads for accepted supplier items, the renditions of pushed photos and the pictures of the Journal have a low priority, so accepting a page of items or receiving a push never holds up emails or payments.

In production, run one `python manage.py run_huey` next to the web server. Start any extra consumer with `--no-periodic`, or the schedule runs twice. Stop it with SIGINT (compose `stop_signal: SIGINT`, systemd `KillSignal=SIGINT`), because SIGTERM interrupts running tasks. Turn on Redis's AOF (`appendonly yes`) so queued tasks survive a Redis crash.

## Formatting

`make format` formats the whole project. Each formatter is a project dependency and reads its settings from the repo, so editors and the command line give the same result.

| Files | Formatter | Settings |
| --- | --- | --- |
| Python | ruff | `[tool.ruff]` in `pyproject.toml` |
| Django templates | djLint | `[tool.djlint]` in `pyproject.toml` |
| JavaScript | Prettier | `.prettierrc` |

Templates use 4 spaces; JavaScript uses Prettier's defaults. `make check-format` reports unformatted files without changing them. On every pull request and push to `main`, `.github/workflows/ci.yml` runs it with `ruff check`, the asset build, `manage.py check`, `makemigrations --check` and the tests.
