# Ecommerce

A server-rendered online store: Django, PostgreSQL, HTMX and Tailwind CSS.

## Setup

Needs Docker, [uv](https://docs.astral.sh/uv/) and Node.

```sh
make setup-dev      # start the database and Redis, install Python deps, create .env, migrate
npm install
make watch          # build CSS and JS, rebuild on change
uv run python manage.py runserver
```

Other commands: `make format`, `make check-format`, `make build`, `make up`, `make down`, `make clean-volumes` (deletes the local database and Redis data), `make worker` (see Background tasks), `make upscale` and `make upscale-renditions` (see Image upscaling), `make describe` (see Product copy), `make push` (see Pushing to production), `make pull` (see Pulling from production).

The debug toolbar shows on pages opened from this machine (127.0.0.1) while `DEBUG` and `DJANGO_DEBUG_TOOLBAR_ENABLED` are on, and skips media files (`common/toolbar.py`). Its Profiling panel, off until ticked, does not work with a threaded server: while using it, run `uv run python manage.py runserver --nothreading`, or the panel is often empty and page requests that overlap answer 500.

Production: `deploy/` has the config files for an Ubuntu 26.04 server behind Cloudflare.

To work with production's catalogue, pages and photos, set `TRANSFER_SSH_HOST` in `.env` and run `make pull` (see Pulling from production).

To start without production: make a product type, a supplier and its feed with `create_product_type`, `create_supplier` and `create_supplier_feed`, which ask for each value (`seed_shipping_rates` needs the supplier to be named `Baakman`). Import the feed, accept the pieces the pages show (`PRODUCTS` in `seed_catalog.py`) and write their copy with `make describe` (see Supplier items and Product copy), because a product without a description is not published.

These commands then fill the storefront. They only add what is missing, so they can be run again, with one exception: `seed_catalog` publishes again any of its pieces that was taken off the shop, with its own name, category and attribute values.

```sh
uv run python manage.py seed_catalog    # categories, filter attributes, and the pieces the pages show
uv run python manage.py seed_home       # the home page content and the search panel's popular searches
uv run python manage.py seed_product    # the written parts of one product page and the bronze craft
uv run python manage.py seed_journal    # the journal's sample topics and stories
uv run python manage.py seed_shipping_rates  # the supplier's parcel rates per country; pieces over 30 kg become freight-only
uv run python manage.py generateimages  # image renditions for photos saved before a rendition was added
uv run python manage.py update_search_vectors  # the search index of every product; run it last
```

### Payments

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

### Email

Every email is rendered, logged as an `OutboundEmail` and handed to the provider named by `EMAIL_PROVIDER`. The default, `mailer.providers.django_mail.DjangoMailProvider`, sends through Django's `EMAIL_BACKEND`, which prints to the console in development.

Production sends through Postmark's API: set `EMAIL_PROVIDER=mailer.providers.postmark.PostmarkProvider` and `POSTMARK_SERVER_TOKEN` (the server's API token; without it the system check `mailer.E001` fails). With `DEBUG` off, `mailer.E002` fails while emails would only be printed, written to a file or dropped, as when `EMAIL_PROVIDER` is missing from `.env`. The token `POSTMARK_API_TEST` makes Postmark check each email and deliver none. A failed system check stops `runserver`, the worker and a deploy (at `migrate`), but not gunicorn, which runs no checks: after editing `.env` by hand on the server, run `ecommerce-manage check`.

- **Domain**: add the sending domain in Postmark and publish the DKIM and Return-Path records it shows, plus a DMARC record. `DEFAULT_FROM_EMAIL` must be an address on that domain and may carry a name, as in `sculpturesly <orders@example.com>`.
- **Approval**: until Postmark approves the account, it delivers only to addresses on the sending domain.
- **Stream and tag**: emails go out on `POSTMARK_MESSAGE_STREAM`, the transactional stream `outbound` by default, tagged with the last part of their template name, such as `order_confirmation`, so Postmark's statistics split by kind.
- **Failures**: a refused email is stored as failed with Postmark's error code and message; the admin's "Send again" action retries it.
- **Bounces and spam complaints**: Postmark reports them to `/mailer/webhook/`. In the Postmark server's Webhooks settings add `https://<your domain>/mailer/webhook/` for the Bounce and Spam Complaint events, with Basic authentication: any user name and `POSTMARK_WEBHOOK_SECRET` as the password. While the secret is empty every webhook is refused. The email is marked as bounced or complained in the admin with Postmark's reason, and the Discord channel is told, without the recipient. When Postmark has stopped sending to the address (a hard bounce or a complaint), the address also leaves the newsletter list. A delayed delivery or an automatic reply changes nothing.

### Logs

The app writes `logs/app.log` and, for errors only, `logs/errors.log`. It never rotates them itself, because the web workers and the task consumer write to the same files; logrotate does it from outside, and the handlers reopen a file once it has been renamed.

In production, `deploy/logrotate.conf` is installed as `/etc/logrotate.d/ecommerce`; it expects the project in `/home/sammy/ecommerce`, run by the user `sammy`. It rotates weekly, or sooner past 50 MB, and keeps eight old files, all but the newest compressed. Check it with `logrotate --debug /etc/logrotate.d/ecommerce`.

In development, `make clean-logs` empties both files.

What a line means:

- **INFO** is a store event that went as intended: an order placed, paid, canceled, shipped or delivered; a payment started, each change of its status and each refund; every Stripe webhook; an email sent; an account registered, signed in, confirmed, deleted, its password changed or reset, and a failed sign-in; a newsletter sign-up, confirmation and removal; a stock alert requested, confirmed and sent; a welcome code issued; a review invite sent, a review submitted, published or rejected, and an address that opted out of invites; a feed run with its counts; supplier items decided or pushed; the store's content dumped, pulled or a pull undone; a product published or unpublished; an order the checkout refused, with the rule's code.
- **WARNING** is something refused or failed that the app copes with or tries again: a webhook with a wrong signature or secret, a webhook for a payment the store does not have, a payment provider that could not be reached to check or close a payment, a payment for a canceled order, a bounced email, a failed feed run.
- **ERROR** needs a person, and also goes to Discord: an email the provider would not take, a payment of the wrong amount, a payment page that could not be opened, a task that failed or could not be queued, a report to PostHog or an ad platform given up on, an unpaid order that could not be canceled, a human check skipped because Cloudflare did not answer or rejects the key, an unhandled exception. The first two reach Discord as a message of their own, with links, in place of the plain error message.
- **Ids, not people**: a line names the order number, the user id, the email's id or the payment's token, never a name, an email address or a postal address. A provider's error text is logged as it came.
- **Tasks**: the per-task lines of huey and `django.tasks` are switched off; the service a task calls says what it did. A failed task is logged once, by huey, with its traceback and the note that names its ids. The consumer's start and stop and each scheduled task's start are kept.
- **Requests**: `runserver` prints its request lines to the console only. In production nginx's access log has every request with its timings.
- **Adding one**: `logger = logging.getLogger(__name__)` in the module, one line once the work is done, with ids as `%s` arguments.

### Background tasks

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
| `newsletter.tasks.delete_unconfirmed_subscribers_task` | every night at 04:15 UTC, with stale stock alerts |
| `accounts.tasks.delete_unconfirmed_users_task` | every night at 04:20 UTC |
| `cart.tasks.delete_stale_guest_carts_task` | every night at 04:30 UTC |
| `payments.tasks.strip_old_webhook_payloads_task` | every night at 04:45 UTC |
| `mailer.tasks.erase_old_email_bodies_task` | every night at 05:00 UTC |
| `mailer.tasks.redeliver_due_emails_task` | every 10 minutes |
| `analytics.tasks.report_due_purchases_task` | every hour at :40 |
| `notifications.tasks.send_daily_summary_task` | every morning at 06:00 UTC |
| `suppliers.tasks.remind_stale_feeds_task` | every morning at 06:05 UTC |
| `reviews.tasks.send_due_review_invites_task` | every morning at 09:30 UTC |

- **Retention**: a guest cart untouched for `GUEST_CART_RETENTION_DAYS` (30) is deleted with the addresses typed into it; it has outlived the session that could reach it. A payment webhook's payload, which holds the customer's name, email and address, is blanked `WEBHOOK_PAYLOAD_RETENTION_DAYS` (30) after it arrived, once it has been processed; one that failed keeps its payload until "Process again" applies it.
- **Retries**: an email that failed for a passing reason (Postmark down, a timeout, a rate limit) is sent again after 1, 2, 4… minutes, up to 8 attempts in about two hours; one Postmark refused is not. `redeliver_due_emails_task` also sends an email still queued after 10 minutes, as when Redis was down as it was queued, unless it was made more than a day ago: such an email is marked failed instead, as is one that failed in a way the provider did not expect, and a person sends them again with the admin's "Send again" action. A task that could not be queued is logged by name, never with its arguments. `requeue_lost_webhooks_task` queues again a Stripe webhook stored in the last three days whose task never ran, and one whose processing failed, for its first hour, which gets it past a failure that passes, such as a database restart; after that hour it waits for a person (Admin, Webhook events, filter "error: not empty", action "Process again"). The PostHog order placed, purchase and refund events and each ad platform's Purchase event are retried the same way, each on its own, so a platform that is down holds up no other.

Photo downloads for accepted supplier items and the renditions of pushed photos have a low priority, so accepting a page of items or receiving a push never holds up emails or payments.

In production, run one `python manage.py run_huey` next to the web server. Start any extra consumer with `--no-periodic`, or the schedule runs twice. Stop it with SIGINT (compose `stop_signal: SIGINT`, systemd `KillSignal=SIGINT`), because SIGTERM interrupts running tasks. Turn on Redis's AOF (`appendonly yes`) so queued tasks survive a Redis crash.

### Supplier items

A feed import writes supplier items, one per SKU, and nothing else. A product exists only for an item that was accepted, so the catalogue holds what the store chose to sell.

```sh
uv run python manage.py import_supplier_feed dropshipping feed.xml            # items, and the stock and prices of accepted ones
uv run python manage.py import_supplier_feed dropshipping feed.xml --dry-run  # the same, rolled back
```

- **Importing**: each row makes or updates a `SupplierItem` with the supplier's name, cost, stock, size and photo address. A SKU in two feeds of one supplier belongs to the feed with the better `priority`. A row that leaves the feed is deactivated, never deleted. When a file would deactivate more than 20% of a feed's items, the run fails and deactivates nothing unless `--force` is given; the new and changed rows it read before that stay. For an item that has a product, the import also updates its stock row and re-prices its variant while the price is still the one the feed gave. A feed price more than 50% away from the last one is held: the variant keeps its price, the stock keeps the last feed price, and every import lists it under the run's price warnings until the feed comes back or someone edits the price by hand.
- **Reviewing**: the admin lists them under Suppliers > Supplier items with the supplier's photo, cost, shop price and stock. Set Status on the rows and save the page, or tick rows and run an action. Running an action discards dropdown changes that were not saved yet.
- **Reviewing one at a time**: "Review one at a time" on that list opens a full-screen page (`/admin/suppliers/supplieritem/review/`) with one item's photo, shop price, size, stock and cost. `A` accepts, `R` rejects, `S` skips, `Z` undoes the last decision, `O` opens the supplier's photo and the arrow keys move without deciding; each decision is saved at once and the next item shows without waiting for it. The strip along the bottom holds the items just decided and the ones coming up, and a click on one opens it again. The filters choose stock, feed, shop price band and status, and start at undecided items in stock. Undoing an accept deletes the product it made. A decision the rules refuse is marked on the strip with the reason beside it. The page is three views on `SupplierItemAdmin`, with `suppliers/static/suppliers/review.js` and `review.css`.
- **Accepting** makes an unpublished product with a default variant and a stock row, and queues the photo download. The product is then ready for `make upscale` and `make describe`, and can be published in the catalog admin once it has a description, a category and a photo.
- **Rejecting** marks the item. A product that is still as accepting made it (never published, no description, one variant) is deleted with it; any other product has to be deleted under Products first, so a dropdown never destroys written copy. Photo files are never deleted.
- **Later imports** never make a product for an undecided or rejected item. An item already has a product when a stock row carried its SKU before the item existed; it then counts as accepted if that product was ever published.
- **Worker**: with `TASKS_IMMEDIATE` on, every accepted row downloads its photo and makes its renditions inside the admin request. To accept a page at once, set `TASKS_IMMEDIATE=False` and run `make worker`.

### Image upscaling

`upscale_product_images` enlarges product photos to 2000 px on their longer side with Real-ESRGAN x4plus. It needs an NVIDIA GPU and the `upscale` dependency group (PyTorch and spandrel), which a plain `uv sync` leaves out:

```sh
make upscale ARGS="--sku TBB-148"  # the photos of one product
make upscale                       # every photo, published products first
make upscale-renditions            # the wide renditions of photos that were already large
```

`make upscale` runs `uv run --group upscale python manage.py upscale_product_images` and passes `ARGS` on. The first run downloads the model weights (64 MB) into torch's cache and checks their hash. A photo takes about 5 seconds on an RTX 2080. Other options: `--published`, `--limit` and `--force`, which enlarges again from the originals.

The enlarged file replaces the product photo, and the photo it replaces is kept as `ProductImage.original`. Nothing is deleted, so the command is safe to stop and run again, and old files and their renditions stay where sent emails link to them. Photos already 2000 px or more are skipped. A photo uploaded in the admin over an enlarged one counts as new.

`UPSCALE_PROVIDER` picks the provider. `ai.providers.resize.ResizeProvider` is a plain resize for trying the flow without a GPU; it only runs with `DEBUG` on.

### Product copy

`describe_products` shows each product's photo to a language model, which writes the name, the one-line description, the long description (two paragraphs for "The piece") and the photo's alt text, and picks the category and the attribute values. An accepted supplier item becomes a product with the supplier's name and nothing else, so this is the step between accepting and publishing. It publishes nothing. The long description shows on the product page as "The piece", in a dark band under the gallery; a product that has a story shows the story there instead. The command needs the `anthropic` package and `ANTHROPIC_API_KEY`:

```sh
make describe ARGS="--sku TBB-148 --dry-run"  # print what would be written for one product
make describe ARGS="--limit 20"               # write the next 20
make describe                                 # every unpublished product that was not written yet
make describe ARGS="--gaps material"          # written products not published yet that still have no material
```

One line is printed per product, then the totals: tokens used, how many products fitted no category, and what the model looked for and did not find on your lists. A product costs about 3,000 input and 900 output tokens. Other options: `--published` (only published products; without it or `--sku`, only unpublished ones), `--force` (also products written before, replacing what they have) and `--workers` (requests at once, 4 by default). A product that fails or is refused stays unwritten and is tried again on the next run; five failures in a row stop the run.

What a run may change:

- **Name and slug**: only on a product that was never published, and only while its name is still the one it arrived with. The supplier's name is kept as `Product.original_name`, and later runs read it from there. With `--force` the name of any never-published product is written again.
- **Description, long description, category, attribute values**: filled where empty; `--force` replaces them.
- **Alt text**: replaced while it is still a name of the product, which is what the image download writes; `--force` always replaces it.
- `Product.writer` records what wrote the copy. `--gaps` only fills, so edits made by hand stay.

The model chooses from what the catalogue has. The category is one of the active categories without subcategories, described by its name and description. A filterable attribute (Material, Subject) is a fixed list of its values, and the model never adds to it. An attribute that is not filterable (Finish, Placement) is free text, stored as a value of that attribute. An attribute added to the product type is filled on the next run for products not written yet; for written ones, run `--gaps` with its slug. The rules of voice and of what may be claimed are in `ai/prompts.py`; the material always comes from the supplier's name, never from the photo.

The model sees the photo from before any enlarging, at most 1,024 px, because an enlarged photo costs about six times as many tokens and shows nothing more. So `make describe` runs before or after `make upscale`.

`TEXT_PROVIDER` picks the provider and `TEXT_MODEL` its model (`claude-haiku-5-5`). `ai.providers.placeholder.PlaceholderProvider` writes stock text without calling anything, for trying the flow without a key; it only runs with `DEBUG` on. Another provider is one class with an `answer` method in `ai/providers/`.

### Pushing to production

The review, the GPU and the copy trials are on a development machine, so finished work is pushed to production over HTTPS: the decision on each supplier item, and the copy and photos of the accepted items' products. Nothing is published by a push; that stays a step in production's admin.

Make a token and put it in both `.env` files: as `TRANSFER_TOKEN` on production, which accepts pushes only while it is set, and as `TRANSFER_REMOTE_TOKEN` next to `TRANSFER_REMOTE_URL` (`https://…`) on the machine that pushes.

```sh
python -c "import secrets; print(secrets.token_urlsafe(48))"                # a token
uv run python manage.py import_supplier_feed dropshipping feed.xml --push   # import here, then send the same file
make push ARGS="--dry-run"                                                  # what would be sent
make push                                                                   # send it
make push ARGS="--sku TBB-148 --force"                                      # one item, replacing what production has
```

Production must already have the supplier, its feeds, the product type with its attributes and the categories, with the same code and slugs; a push matches rows by those, never by id. `--push` sends the feed file once the import here succeeded, and production imports it in its worker and reports to its run list and Discord.

- **What is sent**: rejected items, and accepted items whose product has a description (`--unwritten` adds the others, `--sku` picks one whatever it has). A product's name, both descriptions, writer, category, attribute values, and its photos with their alt text and order. Prices, stock, sizes, the publish state and stories are not sent; production takes prices and stock from its own feed import.
- **Only changes**: both sides keep a digest of what a push or a pull last carried in `SupplierItem.pushed_digest`. The sending side skips an item that did not change since production applied it or it was pulled; `--all` sends everything again.
- **Edits on production stay**: an item whose decision, copy or photos changed on production since this machine last saw it is left as it is and listed as kept; `--force` replaces it. A pull and a push both count as seeing it: `SupplierItem.base_digest` holds the digest of production's copy at that moment, a push sends it along, and production compares. So with two development machines the second never replaces what the first one pushed; it has to pull first. An item this machine never saw is held to the last push from any machine. Publishing is not such a change. A product that was published keeps its name, as with `describe_products`. A rejection never deletes a product: while production has one for the item, the item is kept, with `--force` too; delete the product there first.
- **Photos** have the same file name on both sides and are stored as they were sent, so nothing is encoded twice. A file goes up once, when production asks for it, and production's worker makes the renditions. A photo that left the product on the sending side leaves its gallery on production; the file stays.
- **Gaps**: a category or attribute production lacks is listed as incomplete, the rest is applied, and the item is sent again by the next push.
- **What the token allows**: marking items, making unpublished products from production's own items, writing copy and photos, queueing a feed import, and replacing the highlights below. It cannot publish, delete a product or a file, or read orders, customers or prices. A photo must be a JPEG, PNG or WebP of at most 20 MB and 2048 px (2560 px for the hero) under a `catalog/productimage/`, `catalog/category/`, `content/hero/`, `content/spotlight/`, `content/selectedpiece/` or `content/room/` name; a feed file at most 50 MB, kept in `feed-uploads/` until it is imported.
- **On the server**: serve `transfer/` over HTTPS only (plain HTTP is refused unless `DEBUG` is on), allow request bodies of 50 MB there (nginx: `client_max_body_size`), and give the web process and the worker the same `media/` and `feed-uploads/` folders. The system checks `transfer.E001` and `transfer.E002` fail for a token under 32 characters or a remote that is not HTTPS (localhost aside). If the token leaks, replace it in `.env` and restart.

#### Highlights

The photos and texts that present the themes are made on a development machine too, and `make push-highlights` makes production show the same ones. It uses the same token and settings.

```sh
make push-highlights ARGS="--dry-run"    # the rows that differ
make push-highlights                     # send them, then wait until production shows them
```

- **What is sent**: of every category its headline, description, note band, page photo, banner photos, lead piece and lead photo, with their alt texts; and of the home page the active hero, the active piece in focus, the selected pieces and the rooms, with all their texts and photos. Rows are matched by category slug, by the SKU of a piece and by a room's title.
- **This machine decides**: unlike `make push`, edits made on production to those rows are replaced, and a selected piece or room that production has and this machine lacks is removed there. A category only production has is left alone, and so are its hero and piece in focus while this machine has no active one. Names, slugs, the tree and the publish state of anything are never touched.
- **Gaps**: a category or piece production lacks is left out and listed; the rest is applied.
- **How**: the command prints what differs, sends the bundle, uploads the photo files production asks for, and sends it again. Production's worker makes every size of the new photos and only then writes all rows in one transaction, so a page never names a photo that is not there yet. The command waits until production reads the same (`--wait SECONDS`, 900 unless given) and fails with what still differs otherwise.
- **Before a pull**: `make pull` does not look for highlights that were not pushed, and replaces them with production's. Run `make push-highlights` first.

### Pulling from production

`make pull` replaces the local database's content with production's and fetches its photos, over SSH. Nothing about customers, orders or accounts leaves the server.

```sh
make pull                                    # dump, photos, restore, swap
make pull ARGS="--undo"                      # back to the database from before; again to return
make pull ARGS="--file dumps/content.tar"    # load an earlier dump; contacts no server, copies no photos
make pull ARGS="--skip-media"                # the database only
make pull ARGS="--force"                     # even with work that was not pushed; deletes waiting tasks
```

It needs `DEBUG` on, the compose database running, `ssh` and `rsync` on this machine, and `TRANSFER_SSH_HOST` in `.env` (`sammy@SERVER_IP`; a name from `~/.ssh/config` works too). `TRANSFER_SSH_PATH` is the project's folder on the server, `/home/sammy/ecommerce` unless you set another. The server needs `rsync` and code that has `dump_content`.

- **What comes**: every table listed in `transfer.selectors.CONTENT_MODELS`: the catalogue, page content, journal, shipping, and the suppliers with their feeds, sync runs, stock and items. Beside it, in part: stock changes made by imports and by hand, without the account that made them; vouchers that are not tied to an address; and published reviews, under made-up names and on one canceled stand-in order. Ids stay the same, except those of reviews.
- **What stays**: every other table arrives with its structure only, so a table added later is empty until someone lists its model. Never list one that holds data about a customer, an order or an account. The id counters do come along, so a dump shows how many orders and accounts there were.
- **Photos**: all of `media/`, with the generated sizes, so nothing is rendered again. Only new and changed files are fetched, and no local file is ever deleted. After a change to the sizes in the code, run `generateimages`.
- **The steps**: the server dumps in one database snapshot, which it refuses while a supplier import is running there; the dump is kept as `dumps/content.tar`, and it is restored into a new database, `ecommerce_incoming`. That one is migrated to this checkout, its stock held by orders is released, and it gets an admin account (`admin`, password `admin`). Only then does it take the place of `ecommerce`, which becomes `ecommerce_previous`. When any step fails, the local database is as it was.
- **Work that would be lost**: a pull stops and lists the supplier items whose decision, copy or photos production does not have, and stops while tasks wait for the worker, since they name rows by id. Send the items with `make push` (`--unwritten` for products without a description); a decision taken back to undecided is never sent, so only `--force` gets past it. It only warns about other rows saved since the last pull, such as stories, collections and prices, because a push never sends those; the first pull has nothing to compare with and gives no such warning. Those rows are then in `ecommerce_previous`, until the next pull replaces that.
- **Originals**: a photo from before it was enlarged exists only on the machine that enlarged it. A pull keeps the link to it there.
- **Migrations**: a branch with newer migrations works, once `migrate` has run here; before that a pull cannot look for work that would be lost, and stops unless `--force` is given. A checkout that lacks one of production's is told to `git pull` first.
- **Afterwards** restart `runserver` and the worker, which remember ids and addresses.
- **The dump is confidential**: it has the suppliers' prices and email addresses. `dumps/` is open to its owner only and not in git.

## Formatting

`make format` formats the whole project. Each formatter is a project dependency and reads its settings from the repo, so editors and the command line give the same result.

| Files | Formatter | Settings |
| --- | --- | --- |
| Python | ruff | `[tool.ruff]` in `pyproject.toml` |
| Django templates | djLint | `[tool.djlint]` in `pyproject.toml` |
| JavaScript | Prettier | `.prettierrc` |

Templates use 4 spaces; JavaScript uses Prettier's defaults. `make check-format` reports unformatted files without changing them. On every pull request and push to `main`, `.github/workflows/ci.yml` runs it with `ruff check`, the asset build, `manage.py check`, `makemigrations --check` and the tests.

## Structure

- **Domain apps** (`catalog`, `suppliers`, `content`, `shipping`, `discounts`, `cart`, `orders`, `payments`, `reviews`, `newsletter`, `mailer`, `notifications`, `analytics`, `ai`, `transfer`): models, services, selectors, tasks and admin. No page views.
- **Presentation apps** (`shop`, `checkout`, `blog`): views, forms, URLs, templates and assets.
- **`accounts`**: both. Users and addresses are domain code; the sign-in and account pages are its views, forms and templates.
- **`common`**: code shared by several apps, such as base models, money helpers, the country list, the search query helpers, the HTMX render helper and the icon sprite.
- **`config`**: settings and root URLs.

### Layers

An app's models, services, selectors and tasks import only from apps on a lower row.

| Apps | Owns |
|---|---|
| `shop`, `checkout`, `blog`, `accounts` views | Pages: storefront and cart drawer, checkout, journal, sign-in and account. |
| `reviews` | Review invites after an order ships, buyers' reviews and their moderation, a product's published reviews. |
| `payments` | Starting a payment and handling provider webhooks. |
| `orders` | Placing an order from a cart, payment and fulfillment status, canceling, reopening checkout, the unpaid-order sweep. |
| `analytics` | Visitor statistics and ad measurement: the events sent to PostHog and the ad platforms, the campaign and consent of a visit, the pixels' settings and the product feeds. |
| `cart` | Cart lines, the checkout email, addresses and note, `get_cart_summary`, the one place a cart is priced, and `get_cart_totals`, which adds delivery. |
| `shipping`, `discounts` | Delivery quotes per supplier; voucher checks, the discount amount and the newsletter's welcome code. |
| `transfer` | Moving work between installations: the bundle of a supplier item's decision and its product's copy and photos, applying a pushed bundle, the token-guarded endpoints, and pulling production's content to a development machine. |
| `ai` | Work a model does on the catalogue: enlarging product photos through an upscale provider, and writing a product's copy from its photo through a text provider. |
| `content` | What editors write: the home page's hero, piece in focus, selected pieces and rooms, a product's story, the making and care of a material, the search panel's popular searches, and the journal's topics and stories. |
| `suppliers` | Supplier items and their review, stock, allocation plans and feed imports. |
| `catalog`, `accounts` | Products and variants; users and addresses. |
| `newsletter` | Newsletter sign-ups and back-in-stock alerts: confirming, leaving, sending an alert, and the nightly sweep of unconfirmed addresses. |
| `mailer` | The outbound email log, its queued delivery, and the bounces and spam complaints the provider reports. |
| `notifications` | The messages to Discord: store events, the morning summary and logged errors. |
| `common` | Shared helpers. |

`admin.py` may import models from any app for its inlines, and a management command may import from any app. `analytics` and `notifications` report what happened in other apps, so they also import models, and only models, from apps above them: `analytics` those of `orders`, `notifications` those of every app it reports on. A string foreign key may point upward (`VoucherUse.order`); any other Python import may not.

### Files in an app

A file that is still empty marks where that logic goes.

| File | Holds |
|---|---|
| `models.py` | Schema and constraints. No business logic. |
| `services.py` | Writes that carry business rules: keyword-only functions that take and return model instances and raise the app's named exceptions. |
| `exceptions.py` | One `BusinessError` subclass per business rule, each with a fixed `code` and `message`. |
| `selectors.py` | Computed reads such as totals, quotes and plans, returned as frozen dataclasses. A listing the caller paginates is returned as an unevaluated queryset. |
| `tasks.py` | Thin `<service>_task(id)` wrappers, enqueued with `enqueue_on_commit`. A sweep that runs on a schedule is a huey `db_periodic_task` instead. |
| `providers/`, `feeds/` | Adapters to an outside system: `base.py` defines the interface, `__init__.py` returns the configured one, every other module is one implementation. |
| `forms.py` | Shape and type checks on submitted data. Presentation apps and `accounts` only. |
| `views.py`, `views/` | Read input, call a service or selector, render. |

A plain listing query stays inline in its view; it needs no selector.

Besides `admin.py` and the `analytics` app, five files in domain apps touch HTTP:

- `cart/session.py` finds the cart for a request: the signed-in user's cart, or the guest cart whose token is in the session. `shop` and `checkout` both need it and may not import each other.
- `shipping/session.py` finds the country a visitor most likely wants delivery to, and keeps the one chosen at checkout in the session. `shop` and `checkout` both need it.
- `payments/views.py` is the provider webhook endpoint: verify the signature, store the `WebhookEvent`, queue a task, return 200. No HTML.
- `mailer/views.py` is the email provider's webhook endpoint: check the secret, mark the bounced or complained-about email, take a lost address off the newsletter list, return 200. It is the one place `mailer` reaches up to `newsletter`. No HTML.
- `transfer/views.py` holds the push endpoints: check the token, read the body, call a `transfer` service, answer in JSON. No HTML. `transfer/remote.py` is the client that calls them. `transfer/pull.py` runs the programs behind a pull (`ssh`, `rsync`, `pg_restore`) and swaps the databases; what it prints is up to the `pull_content` command.

`analytics` works on requests and responses throughout: `middleware.py` and `campaigns.py` keep a visit's campaign in the session, `context_processors.py` gives templates the PostHog and pixel settings, `events.py` and `pixels.py` add events to a page or a response, and `views.py` serves the product feeds as CSV and takes the consent banner's `landing/` post. No HTML.

### Purchase flow

1. **Cart**: a `shop` view validates the POST with a form, finds the cart, calls a cart service and renders the drawer from `get_cart_summary`. Routes: `cart/` (drawer), `cart/add/`, `cart/line/<pk>/` (quantity, 0 removes). Every template can read the lazy `cart_summary`, `cart_delivery` (its delivery estimate, below) and `cart_suggestions` (up to three pieces in stock from the top-level category of the piece added last, from `cart.selectors.list_cart_suggestions`, shown under the lines). The cart forms and the header's cart link also work before the scripts load: a plain request gets the cart page (`shop/pages/cart.html`, the drawer's region on a page of its own), and a plain add is sent on to it.
2. **Order**: the `checkout` view validates the form, stores the email, addresses and the customer's optional note on the cart with `set_checkout_details` and calls `place_order`, which in one transaction prices the cart again with its stock rows locked, reserves the stock, writes the order with its lines and fulfillments, records the voucher use and deletes the cart. The session remembers the order.
3. **Payment**: the view then calls `start_payment` outside that transaction, which finds or creates the Stripe customer and opens a Checkout Session, and redirects to it. If the page cannot be opened, for any reason, the payment is kept as failed and the customer gets their cart back with a message. The analytics ids of the visit are kept on the way, and the newsletter wish is remembered in the session; the sign-up is made once the order is paid or its payment is processing (at once for a card charged on the page, otherwise when the thank-you page opens). Neither is needed to pay, so a failure of one is logged and the order goes on. Each piece is one of its lines, with its variant under the name, its SKU in the line's metadata and the product's first photo (sent only when `SITE_URL` is https, since Stripe loads it from its own servers). Delivery is its shipping charge, listed also when free, with the arrival window in business days (`HANDLING_DAYS` plus the slowest parcel's transit), and a discount is a one-off coupon of the exact amount.
4. **Confirmation**: Stripe sends the customer to `checkout/thank-you/<order token>/`, which checks the payment once so the page is right before the webhook lands; while a payment is being confirmed, the page's poll asks Stripe again every 30 seconds, so a lost webhook does not wait for the sweep. The webhook task marks the order paid, emails the confirmation and sends the store a new-order email at `NEW_ORDER_EMAIL` (set it in `.env`; it defaults to `STORE_INBOX_EMAIL`, and an empty value turns it off), with the pieces and SKUs, the address and phone, the note and a link to the order in the admin. A customer who comes back to `checkout/` without paying, by Stripe's back link or the browser's Back button, gets the session expired and their cart back from `reopen_checkout`, which cancels the order and releases its stock. If Stripe leaves the session open, the order is left as it is, since the customer could still pay on it, and the page asks them to reload in a moment. An order left unpaid is canceled by the sweep once its payment page has closed: `PAYMENT_CHECKOUT_TTL_MINUTES` plus `ORDER_ABANDONED_GRACE_MINUTES` after it was placed, with no page still open (and after `ORDER_UNPAID_TTL_HOURS` in any case, unless a payment is being processed or brought money in). A customer who comes back after that gets their cart back once: the sweep's cancellation email links to `checkout/resume/<order token>/`, which asks first (mail scanners open links, and the cart comes back only once) and sends an account's order to sign in.

**With the card form on the checkout** (`StripeElementsProvider`), steps 3 and 4 happen in the same request. `components/payment.js` mounts the Payment Element for the total the server rendered, and on "Pay" turns the card or wallet into a ConfirmationToken, which the form posts with the amount the button showed. `_place` first sends a session whose earlier order is still unpaid back to `checkout/` to settle it, and refuses a posted amount that is not the cart's current total, so a stale total places no order. It then places the order as above and saves the session at once, so the browser keeps its order even if the rest of the request fails; then `payments.services.pay_order` refuses a total that is not the one shown, creates a PaymentIntent for `order.total`, stores its id, and only then confirms it with the token, so a webhook about the charge always finds its payment. What happens next depends on Stripe's answer:

- **Paid or processing**: the state is applied at once through `_apply_state` and the customer goes to the thank-you page; the `payment_intent.succeeded` webhook that follows changes nothing.
- **The bank wants the customer** (3D Secure, or a bank's own page for iDEAL, Bancontact and the like): the response carries the `payment:action` event with the intent's client secret, and `stripe.handleNextAction` shows the bank's step. Done, the browser goes to the thank-you page, which checks the payment itself. Failed or abandoned, it goes to `checkout/?approval=failed`, which cancels the intent and gives the cart back, exactly as for a customer who returns from the hosted page. Stripe reports a refusal at this step as `payment_intent.payment_failed`: the webhook marks the payment failed with the bank's reason, counted like any other refusal, and `close_refused_payment_task` cancels the intent, so its client secret cannot be used for another card. A plain reload of `checkout/` while the bank's step is still open cancels nothing: `payments.services.pending_approval` finds the approval still wanted and `checkout/pages/approve.html` offers it again through the `paymentResume` component, with "Cancel and return to my cart" (a POST to `checkout/cancel/`) as the way out. A bank's page returns to the thank-you address with Stripe's parameters on it; the view redirects to the bare address first, so the client secret never reaches analytics, and sends an order whose payment failed on to `checkout/`.
- **Refused** (a declined card, or a token Stripe does not know, such as one a script made up): the intent is canceled, the payment is kept as failed with the bank's reason on its event and no Discord message, and the order is reopened as a cart in the same request, with Stripe's wording beside the card form when the card was declined and the store's own otherwise. The refusal is recorded even when Stripe's `payment_intent.canceled` is applied first. No unpaid order is left behind; each refused attempt leaves one canceled order, which account pages already leave out. To slow down someone trying stolen cards, a buyer with `PAYMENT_REFUSAL_LIMIT` (5) payments refused or still pending within `PAYMENT_REFUSAL_WINDOW_MINUTES` (60) is not charged again until the oldest falls out of the window. The buyer is the account when signed in and the email for a guest, so refusals a guest collects with someone's email do not lock that person's account out; a token Stripe did not know involves no card and is not counted; and attempts of one buyer are counted under a lock, so sending several at once gains nothing. Once `PAYMENT_REFUSAL_ALERT` (10) refusals over all customers, unknown tokens included, fall within the window, Discord and `STORE_INBOX_EMAIL` are told, and not again for `PAYMENT_REFUSAL_ALERT_COOLDOWN_MINUTES` (60). The limit is per buyer, not per visitor: Stripe Radar and nginx's limits per address remain the main defence.
- **Unknown** (Stripe timed out while confirming): the view asks `close_order_payment` to cancel the intent. Canceled, the cart comes back; paid after all, the customer goes to the thank-you page; unreachable, the order is kept and `checkout/` asks them to reload; until it can be checked, a new order from that session is not placed. `pay_order` holds an advisory lock on the order while it charges, and `close_order_payment` refuses to close a payment under that lock, so a second tab opening `checkout/` cannot cancel a charge that is still being confirmed. Calls made while a customer waits are given 2 seconds to connect and 9 to answer and are not repeated, so the longest chain of a checkout request (customer, intent, confirmation, cancellation, a last look) answers within nginx's 60 seconds; the sweeps and webhook tasks keep 5 and 15 seconds and one retry.

A PaymentIntent never expires at Stripe, so the store closes it. One refused in the browser is canceled within moments, by the `payment_intent.payment_failed` webhook's task, or by the customer's return to `checkout/`. One that nobody finished is canceled by `sync_due_payments_task`, which looks only at payments past their `expires_at`, `PAYMENT_CHECKOUT_TTL_MINUTES` after they were opened; the unpaid-order sweep then works as it does for hosted pages. A payment canceled this way while it was processing, as a delayed method that failed at the bank would be, posts to Discord. An order with nothing to pay (a discount that covers it) is marked paid without Stripe. The customer's country and postcode are not asked twice: the form's billing details go to Stripe with the token.

`payments.services._apply_state` is the one place a payment changes status. What a customer's pages say about an order's money comes from `payments.selectors.get_order_payment_state`, and a customer who comes back from the payment page has it closed by `payments.services.close_order_payment`; the checkout views only turn the answers into notices. Each status is applied once, so a repeated or late webhook changes nothing, and payments never cancel an order. Money that arrives for an order canceled in the meantime stays paid and is posted to Discord, as is a payment whose amount does not match the order (partly paid) and a second payment of an order another payment already paid, which changes nothing on the order, not even one refunded since; refund them by hand in Stripe (Admin, Payments, "Needs a refund" lists them, a mismatched one until it is refunded in full). Refunding a second payment leaves the order as it is. A `payment_intent.succeeded` for a card-form payment the store does not have is stamped as processed and reported to Discord and by email, since no order will be marked paid for it. The customer's checkout tells them, once, that the money will be refunded, and forgets the order; the thank-you page says a mismatched payment is being checked, and a refunded order that it was refunded, instead of waiting for the payment. Once a mismatched payment is refunded in full, the sweep cancels its order; one refunded only in part keeps its order for a person to settle, since the store still holds money for it. The sweep cancels a fully refunded one without the "nothing was charged" email.

**Refunds are made by hand only.** The shop has no code that gives money back: refund in the Stripe Dashboard, and the `charge.refunded` webhook records it on the payment and the order. Give the restricted key no Refunds permission, so not even a bug or a leaked key can refund.

### Delivery

Each supplier ships its own pieces on its cheapest active `ShippingMethod`, priced by `shipping.selectors.get_shipping_quote`. A package holds at most `max_items_per_package` pieces and the country's heaviest weight band; a larger shipment is split, and each package pays the band of its own weight. With Baakman's 3 per package, 1 to 3 pieces pay the rate once, 4 to 6 twice and 7 to 9 three times. A freight-only piece, a country without a rate, or more packages than `max_packages` make the cart undeliverable, and `ShippingQuote.problem` says which, so checkout can word it. `ShippingRate.cost_price` is what the supplier charges; `price` is what the customer pays, VAT included (seeded as cost + 21%, rounded up to a whole euro). Pieces of a product with `has_free_shipping` are left out of `price`, but still count for `cost_price` and the number of packages.

- **Before checkout**: the product page, the cart and checkout show "Delivery to Germany 17.00 EUR, arrives 18–24 Dec". `shipping.session.get_visitor_country` picks the country: the one chosen at checkout (kept in the session), else Cloudflare's `CF-IPCountry` header, else the region of the browser's first language; checkout starts with it selected, unless the cart or the account already has an address. The product page quotes one unit from the piece's own stock, the cart its whole plan, both through `get_shipping_quote`, so the figures match checkout. `estimate_shipping` adds `HANDLING_DAYS` (1 to 2) of packing to the carrier's days, skipping weekends; holidays are not known. A country that is not known or has no rate shows the general line instead, as does a cart with a freight-only piece; that piece's own page says it travels by freight carrier. Cloudflare sends `CF-IPCountry` only with IP Geolocation on (Network settings).

### Shipping an order

Staff ship from the order's page in the admin. In the parcel row they type the supplier's reference, the carrier, the tracking number and the tracking page, set Status to Shipped and save. The save stores what they typed, then `ship_fulfillment` consumes the reserved stock, moves the order to fulfilled or partially fulfilled, logs the event under their name and emails the customer the tracking. Later, Status: Delivered runs `deliver_fulfillment`.

- **One step at a time**: the dropdown offers only the step `orders.selectors.next_fulfillment_status` allows: Shipped once the order is paid and not canceled, then Delivered. Otherwise it is disabled. Parcels cannot be added or deleted by hand, and the order's status and payment status are read-only; only payments, the sweeps, shipping and a customer's return to checkout change them.
- **Saving**: the order and parcel admins save only the fields that changed, never whole rows, so a double-clicked Save or a webhook that lands while the page is open cannot put back old values. A step the service refuses, such as shipping a parcel that already left, shows its reason and changes nothing else.

### Discounts

Discount codes are `discounts.Voucher` rows, made in the admin: a percentage or a fixed amount, with an optional minimum subtotal, start and end, a usage limit overall and one per customer. `discounts.selectors.get_voucher_discount` checks a code and works out the amount: a percentage of the pieces' subtotal rounded half-up, or the fixed amount capped at the subtotal. Delivery is never discounted. A code matches whatever its case.

- **Applying**: the checkout's "Add a discount code" box posts to `checkout/discount/`, and `cart.services.set_discount_code` keeps the code on the cart only when it holds. `get_cart_summary` checks the cart's code each time it prices the cart, so a code that expires, runs out or loses its minimum shows why beside a Remove link and takes nothing off.
- **Uses**: `place_order` checks the code once more with the voucher row locked, so two orders cannot both take the last use, and records a `VoucherUse` for the order. A use counts for the account that placed the order and for its email, so guests are limited too. Canceling an unpaid order deletes its use; `reopen_checkout` puts the code back on the cart.
- **Stripe**: the payment page gets a one-off coupon of the order's exact discount, named after the code, so Stripe shows the discount and charges the order's total to the cent. One coupon is made per discounted payment page.
- **Personal codes**: a voucher with an `email` holds only for orders placed with that address; the check runs once an email is known, the cart's or the signed-in customer's, so a guest can type the code before it.
- **Welcome code**: confirming the newsletter calls `discounts.services.issue_welcome_voucher`, which emails a one-use personal `WELCOME-…` code for `WELCOME_DISCOUNT_PERCENT` off the pieces (default 10; 0 turns it off), valid for `WELCOME_DISCOUNT_DAYS` (default 60). An address gets one welcome code ever, so leaving and joining again gives none. The home sign-up and the checkout opt-in name the offer while it is on.

### Search

`catalog.selectors.search_products` finds the published products that are not adult for the search page, `search/?q=`, and for the header's search panel. While the visitor types, the panel asks `search/suggestions/?q=` and shows the matching categories and the first four pieces.

- **Index**: `Product.search_vector` is a weighted `tsvector` in the english configuration, with a GIN index. The name weighs most (A), then the category with its parent and the filterable attribute values such as material and subject (B), then the description (C). `catalog.services.update_search_vectors` writes it, and `Product.search_words`, its words as plain text for close matches. `publish_product`, `set_product_attribute_values` and `move_category` call it; a renamed category, attribute or value rewrites only the products that carry its name, through `update_search_vectors_of`; `manage.py update_search_vectors` rebuilds every product.
- **Matching**: `common.search.text_query` builds the query, for products and for journal stories alike. Every word must start a word of the index, so results come while typing and "horses" finds "Horse". The last word also matches as a plain prefix, because the english configuration drops stop words such as "he" and "her", the start of "heron". Results rank by `ts_rank`, sold-out pieces last.
- **Close matches**: when no product matches every word and the query has at least four letters, products whose name or index words look like the query are shown as close matches, so "bronse" finds the bronze pieces. The test is pg_trgm word similarity of at least 0.5 against the name or `search_words`, both with a trigram GIN index, so only likely products are ranked; the selector sets `pg_trgm.word_similarity_threshold` to the same 0.5 for its transaction so the indexed `%>` prefilter agrees. The extension is installed by `TrigramExtension()` in the catalog migration. Letters swapped in a short word, as in "heorn", find nothing.
- **Page**: the search page shares the category grid, `shop/partials/listing.html`: the same filters, a "Best match" sort, and `q` kept in every link. It is marked `noindex`.
- **Panel**: popular searches are `content.PopularSearch` rows, edited in the admin. Recent searches stay in the visitor's browser.

### Search engines

- **Product data**: a product page carries schema.org `Product` data with the brand, the sizes, one `Offer` per variant, the return policy and, per country, what delivery costs and how long it takes. The delivery rates are the piece's own weight band from the shipping rates, grouped where countries share a price and days; a freight-only piece states none. `shop/markup.py` builds the pieces and holds the return promise: 14 days, at the customer's cost, to the Netherlands. The packing time, 1 to 2 working days, is `HANDLING_DAYS` in `shipping/selectors.py`, which the delivery dates use too. Change them there and in the copy that repeats them: the help and legal pages, and the product, contact, thank-you and account pages.
- **Ratings**: a product with published reviews adds `aggregateRating` and the reviews the page shows (`shop.markup.ratings`), so search results can show its stars; one without reviews claims no rating.
- **Store data**: the home page carries the `OnlineStore` with the same return policy, which Google uses as the default for every product.
- **Titles**: a product's title is its name, its material and the noun of the nearest category that has one (`Category.noun`, such as "statue"), each left out when the name already says it: "Diana the Huntress · Bronze statue". `catalog.selectors.get_product_title` builds it for the page and the ad platforms' feed alike. A category's title is `Category.seo_title` when set.
- **Categories**: a subcategory page has its own heading and description under a link to its parent, the nearest photo up its path, and a `BreadcrumbList`. A subcategory chosen from the bar swaps the heading along with the listing.
- **Moved pages**: changing a product's or category's slug in the admin keeps the old one as a `SlugRedirect`, which a missing slug is looked up in before a 404; it leads permanently (301) to the current address, keeping the query. An unpublished product leads to the nearest active category above it with a temporary redirect (302), since it may come back.
- **Collections**: a published `catalog.Collection` has a page at `collection/<slug>/` with its own heading, intro, photo and SEO title, built from the category hero and grid: the same filters and paging, the editors' order from the admin as the default sort ("Our selection"), sold-out pieces last, and a `BreadcrumbList`. The header's shop menu links every published collection, the footer the first four. An unpublished one is not found.
- **Sitemap**: `sitemap.xml` lists the fixed pages, active categories, published collections, published products that are not adult, stories and topics, with addresses built from `SITE_URL`. A product's date is the latest change to it, its variants or its photos; a topic's is its latest story. Pages without a reliable date carry none.

### Stripe customers

A guest has one Stripe customer per email; a signed-in account has one of its own. The first time an account with a confirmed email pays, the guest customer with that email becomes the account's, history included, and a changed account email is sent to Stripe before the next payment. Stripe cannot merge two customers, so an account that already has one keeps it.

### Accounts

- **Signing in**: the sign-in page takes an email address (the backend also accepts a username, for staff), and only once that email is confirmed. Signing in folds the guest cart's pieces, email, note and code into the account's cart (`merge_guest_cart`), but not its addresses, which may be another person's on a shared computer, and gives the account the guest orders placed with its email (`claim_guest_orders`), so an order placed before the account existed, or while signed out, joins it. Confirming an email claims them too.
- **Creating one**: the create-account page answers "check your email" whether or not the address already has an account, so it never tells a stranger whose address is known. The owner of an existing account gets an email saying someone tried, with links to sign in or choose a new password (`remind_account_owner`); one that still awaits confirmation gets its link again, and keeps the password it was created with. An account whose last link went unopened for a day past the link's life is deleted by `delete_unconfirmed_users_task` along with the account emails sent to it, unless it is a staff account or has an order.
- **Links**: confirmation and email-change links carry an opaque token that points at an `EmailConfirmation` row; a new address replaces the old one only once its link is opened and confirmed there: the GET asks and the POST confirms, because mail scanners open links. The POST takes the account's password and signs the visitor in: anyone can create an account with someone else's address, so the link alone must not switch that account on. Whoever does not know the password chooses a new one by email, which confirms the address as well. Password reset uses Django's token generator and signs the visitor in. A reset link, or a confirmation link asked for again, is not sent to an address that had one in the last `EMAIL_LINK_COOLDOWN_MINUTES` (5); an email change has no such wait, but takes the account's password each time. A confirmation link that has not expired is sent again unchanged, so the first email still works.
- **Email log**: an email carrying a one-time link is marked `is_sensitive` and its body is erased once it is sent; `mailer.tasks.erase_old_email_bodies_task` erases every body after `EMAIL_BODY_RETENTION_DAYS` (30), every night at 05:00 UTC, and an erased email is never sent again. Deleting an account deletes the log of emails sent to it.
- **Account pages**: every view is wrapped in `account_required`, which sends anyone signed out to sign in and back; for an htmx request it answers with `HX-Redirect`, because htmx would follow a 302 inside the swap. Each row of the details page posts to its own URL and gets its partial back; a saved row is swapped whole with `HX-Reswap: innerHTML`, because a morph keeps typed values and the passwords would stay on the page. Saving the name also sends the header's account label out of band.
- **Orders**: `list_account_orders` leaves out abandoned checkouts (canceled before payment). `get_order_details` loads any number of orders in seven queries and works out each one's stage and parcels. "Complete payment" posts to `checkout/resume/<token>/`, which hands the order to checkout, where it is reopened like an order whose customer came back from Stripe.
- **Tracking**: staff paste the carrier's tracking page into `Fulfillment.tracking_url` (see Shipping an order); until they do, the parcel shows its carrier and number without a link.
- **Order emails**: the confirmation and shipped emails link to the order through `{% order_path order %}` (`orders/templatetags/orders.py`): an account's order opens in the account, a guest's on its thank-you page. The shipped email's button follows the parcel when there is a tracking link.

### Newsletter

The sign-up forms on the home page and in the footer post to `newsletter/`, and htmx swaps the answer into the form that sent it, picked by `fragment_target`. Without JavaScript the same post gets a page of its own while the human check is off; with it on, the post is refused, because the check needs JavaScript (see [Unwanted traffic](#unwanted-traffic)). The checkout has an unticked "Email me new pieces" box; ticked, it signs the order's address up the same way once the order is paid or its payment is processing. Signing up is double opt-in:

- **Signing up**: `newsletter.services.subscribe` stores the address as a pending `Subscriber` and emails a confirmation link. An address already confirmed, or sent a link in the last `EMAIL_LINK_COOLDOWN_MINUTES` (5), gets nothing more.
- **Confirming**: `newsletter/confirm/<token>/` asks first and sets `confirmed_at`, the record of consent, on the POST, for the same reason as an account's link. It then emails the welcome code (see Discounts). A sign-up not confirmed within `EMAIL_CONFIRMATION_TTL_HOURS` (48) no longer can be, and the nightly sweep deletes the address.
- **Leaving**: `newsletter/unsubscribe/<token>/` asks first and deletes the address on the POST, because mail scanners open the links in an email. Every newsletter email should carry this link.
- **Sending**: the list stays in the database. The admin lists the subscribers and exports the confirmed ones as CSV.

**Back-in-stock alerts**: a sold-out piece's page has a "Tell me when it's back" form for the chosen variant, posting to `stock-alert/`. `newsletter.services.request_stock_alert` stores a `StockAlert` and emails a confirmation link to `stock-alert/confirm/<token>/` (asked on GET, confirmed on POST), with the same `EMAIL_LINK_COOLDOWN_MINUTES` wait before the link for one piece is sent again and the same `EMAIL_CONFIRMATION_TTL_HOURS` expiry. Only a published variant that is sold out takes an alert; one that came back while the page was open is answered as such. The signed-in customer's own verified address is confirmed at once; every other address gets the same answer, so the form tells nothing about who subscribes. `suppliers.services.send_due_stock_alerts` runs every 15 minutes and emails each confirmed alert whose variant is published and has units for sale again, whatever brought them back, then deletes it. The nightly sweep deletes unconfirmed alerts and any older than a year. The admin lists the alerts, which shows the demand for sold-out pieces.

### Unwanted traffic

Each kind of unwanted traffic is stopped at the one layer that can see it.

| What | Stopped by |
|---|---|
| Scanners, and programs at `/admin/` | Cloudflare's two custom rules |
| One address asking too much | nginx: 20 requests a second and 60 writes a minute per address, over all pages together; `static/`, `media/`, `transfer/` and the Stripe and Postmark webhooks have no limit |
| Programs posting a form | the human check below |
| The same link emailed again and again to one address | `EMAIL_LINK_COOLDOWN_MINUTES` in the service that sends it; an email change asks for the password instead |

- **The human check** is Cloudflare Turnstile. It guards the posts that send an email, open an account or test a password: newsletter, back-in-stock alert, contact, sign in, create account, forgot password, resend confirmation and confirming an email. It is off while `TURNSTILE_SITE_KEY` and `TURNSTILE_SECRET_KEY` are empty, as in development; Cloudflare's test keys in `.env.example` switch it on locally.
- **In the browser**: `components/human.js` runs on every `form[data-human]`. Nothing loads until the visitor points at or focuses the form; then Turnstile's script fetches a token, without showing anything unless Cloudflare wants a click, in the holder at the end of `shop/base.html`. The token joins the form's htmx request as the `human` field; a form posted before its token arrived waits for it. The value of `data-human` names the form in Turnstile's analytics.
- **On the server**: `common.turnstile.human_required` on the view asks Cloudflare about the token before the view runs. A refused post gets a 403, which htmx does not swap and the component shows as a notice, and is logged as `Human check refused at <view>: <reason>`; it sends no email, no Discord message and no analytics event. If Cloudflare cannot be reached or rejects the secret key, the post passes and the error is logged, so a fault locks nobody out.
- **Another form**: put `@human_required` under the view's `require_*` decorator and `data-human="name"` on the form. The form must post through htmx.
- **Not checked, on purpose**: the cart and the checkout, where nothing should stand between a customer and an order; nginx's write limit bounds them, and Stripe screens the cards. The thank-you page's "Create account" form has no check either; it is reached only through an order's secret address, only once the order is confirmed, and only opens an account for that order's email.

### Reviews

Only buyers review, so every review is a verified purchase:

- **Invites**: `reviews.services.send_due_review_invites` runs every morning and emails the buyer of each order that is paid in full, has all its pieces shipped, and whose last parcel left between 7 and 30 days ago, so orders from before reviews existed are never asked. Orders with a returned parcel, an address that opted out, or an invite already are skipped. The email links to `review/<token>/`, valid for 90 days, and to `review/<token>/stop/`, which asks first and then records a `ReviewOptOut`. The checkout's email hint and the privacy page tell buyers about this one request.
- **Writing**: the review page shows one card per product of the order that is still on sale (an order with none gets no invite), each with stars, an optional headline and text, and the name to show, suggested as "Ann S." from the delivery address. htmx swaps the posted card for a thank-you. `submit_review` allows one review per product per order while the order is still paid in full and no parcel of it came back (`reviews.selectors.order_takes_reviews`; the page of such an order says it takes no reviews instead of showing the forms), stores it pending and tells Discord.
- **Moderating**: the admin's Reviews list has Publish and Reject actions, which go through `publish_review` and `reject_review`; the customer's words cannot be edited.
- **Showing**: a product's page shows its rating under the price, linking to a "What owners say" section with the average and the latest six published reviews (`reviews.selectors.get_product_reviews`, over all its variants), and the same in its schema.org data.

### Analytics

Visitor statistics go to PostHog (EU cloud). `POSTHOG_ENABLED` switches all of it: while it is off, PostHog's script is not loaded and nothing is sent to it, and the banner shows only when an ad platform is on, with the Ads choice alone. Turning it on needs `POSTHOG_PROJECT_TOKEN`, or the system check `analytics.E001` fails.

- **Browser**: `analytics/posthog.html` holds PostHog's snippet, included by `base.html` when the `posthog` context value is set. The library itself is fetched only once the page has loaded and the browser is idle, so it never competes with the page. It is left out for staff and on every page whose address carries a `token`, such as order and reset links; those pages also send only their origin as referrer.
- **Consent**: the banner (`shop/partials/consent_banner.html`, `components/consent.js`) is a `<dialog>`: a bar across the foot of the screen, modal over a dimmed, locked page. Its first step offers Accept all and a quiet Manage cookies cell, with no refusal; Manage cookies shows Statistics (PostHog) and Ads (Meta, TikTok and Pinterest, naming those switched on) separately, both ticked until the visitor has answered, with Save choices, Back and a quiet Decline all. It opens by itself on every page, the checkout included, while a choice on offer has no answer, and Escape does not close it then. On the legal pages, which it links to, it opens as a plain bar without the scrim or the lock, so the policy can be read (`{% block consent %}` with `is_quiet=True`); Cookie settings in the footers opens it anywhere, on the Manage step. A gold rule along its top, a Cookies label and the upward `shadow-rise` set it apart from the dark sections of a page. The answer lives in the `consent` cookie as `statistics` and the ads choice, or `no-…`; the server reads the same cookie (`analytics.pixels.has_consent`). The ads choice is named after the platforms that are on, such as `ads-meta-pinterest` (`analytics.pixels.ads_purpose`), so switching another platform on asks every visitor again. PostHog runs with `cookieless_mode: "on_reject"` and `opt_out_capturing_by_default`, so a visitor who has not answered is counted like one who said no: pages and clicks, without a cookie or a replay. A yes to statistics sets PostHog's cookie and allows session replay. The ad pixels load only after a yes to ads, and their cookies are deleted on every page while there is no yes for the platforms on now; a page checks the answer again before each event and when it comes back into view, so a no given in another tab holds. A new ads answer replaces any earlier one, so the cookie holds one. The privacy, cookie and help pages describe all of it, the ticked boxes included, and the banner's two sentences say the same in short; change them together.
- **Custom events**: a view calls `analytics.events.track(response, Event.X, **properties)` on a successful htmx response. The event rides on the `HX-Trigger` header as `analytics:capture`, and `core/analytics.js` hands it to PostHog, so the visitor's consent applies. An event that happens as a whole page opens, such as `product_viewed` or `checkout_started`, goes in the context as `analytics_events = page_events(Event.X, …)`; `posthog.html` prints it and `core/analytics.js` reports it on load. Every event name is in `analytics.events.Event`. Properties never hold a name, an email, an address or text the customer typed: a refused checkout or discount code reports the rule's code only, and a checkout form with mistakes the names of the fields.
- **Funnel**: `product_viewed` → `cart_item_added` → `checkout_started` → `order_placed` (sent from the server once Stripe's page is open, as the browser leaves for it, or once the card form's charge is made) → `purchase_completed`, with `checkout_failed` and `discount_refused` along the way.
- **Identity**: the PostHog settings carry the signed-in customer's id; with statistics allowed the browser calls `identify` with it after sign-in, and `reset` once a signed-out page finds an identified visitor.
- **Campaigns**: for a visitor who allowed statistics or ads, `analytics.middleware.CampaignMiddleware` keeps the UTM tags and referring site of a landing in the session, and the banner posts the landing page to `landing/` when the visitor says yes on it. Checkout copies them onto `OrderVisitor`; they go with the order's PostHog events and show as Source in the Discord message of a paid order. No campaign is kept before a yes.
- **Purchases**: `mark_order_paid` enqueues `capture_purchase_task`, which posts `purchase_completed` to PostHog from the server, so a buyer who never returns from the payment page is still counted. For a buyer who allowed ad measurement, a `report_purchase_task` per ad platform sends the Purchase event to Meta, TikTok and Pinterest, but only to the platforms their answer named (`OrderVisitor.ads_platforms`, kept at checkout); `OrderVisitor.reported_platforms` records which have it, and the browser details kept for them are erased once all do. `report_due_purchases_task` queues a platform's report again, once, when it is still missing after 3 hours (`OrderVisitor.report_retried_at`; a platform that refused it is not asked every hour, and a sweep that did not run is made up by the next), and erases those details after 7 days, the oldest event the platforms take; an order canceled unpaid loses them at once. Details are hashed the way the platforms expect; a phone number typed without its country code takes the address's country (`phonenumbers`), and an invalid one is left out. The checkout's InitiateCheckout keeps one event id until the cart's contents change, so reloading the checkout counts once. For a visitor who said yes, `core/analytics.js` adds their PostHog ids to every htmx request, and the checkout stores them in `OrderVisitor`, which ties the purchase to the visit. Without them the event is anonymous.
- **Search text**: what a visitor searched for is not sent. `before_send` in `posthog.html` drops `q` from every URL and referrer property, and the page title with it; the ad platforms' Search events carry no `search_string`; and the server's events leave `q` out of the page address. The ad pixels in the browser still see the page's address.
- **Replay privacy**: PostHog hides everything typed into a field. An element that prints a name, an email or an address carries the class `ph-no-capture`; add it to any new one.
- **In PostHog**: turn on cookieless server hash mode and session replay in the project settings, and set a billing limit of 0 on each product to stay on the free tier.

### Ad platforms

Meta, TikTok and Pinterest each have a browser pixel (`core/pixels.js`) and a server copy of each event (`analytics/meta.py`, `tiktok.py`, `pinterest.py`), sent under the same event id so the platform counts it once. A purchase, and any event on a page whose address carries a token, comes from the server only. While `META_TEST_EVENT_CODE` or `TIKTOK_TEST_EVENT_CODE` is set, the server's events show in that platform's Test events tool. Each is switched on by its `*_ENABLED` setting, which needs its ids and token (system checks `analytics.E002` to `E004`). Events use Meta's names (`analytics.conversions.Conversion`); `TIKTOK_NAMES` and `PINTEREST_NAMES` translate them, Pinterest's tag taking its API name without underscores (`add_to_cart` is `addtocart`).

- **Pinterest**: `PINTEREST_TAG_ID` is the tag's id; the server's events go to the ad account `PINTEREST_AD_ACCOUNT_ID` with a Conversions API token, `PINTEREST_ACCESS_TOKEN`. A product view is a `page_visit`, a purchase a `checkout`. The click id comes from the `_epik` cookie or the `?epik=` of the landing.
- **Catalog feeds**: `feeds/<platform>.csv` lists every published variant with a photo that is not freight-only, by SKU, the id the events carry: `meta`, `tiktok` (id column `sku_id`), `pinterest` and `google`. Pinterest's and Google's add `adult` from `Product.is_adult`, as `true`/`false` for Pinterest and `yes`/`no` for Google; Pinterest does not show adult pieces at all. Meta's and TikTok's leave adult pieces out, since they have no such column. Google's also says `identifier_exists=no` (the pieces have no GTIN), writes availability as `in_stock`, and carries `shipping_weight` and one `shipping(country:price:min_transit_time:max_transit_time)` column per country, from the same rates as the product page. Point each platform's scheduled fetch at its address. Each process keeps one built feed per platform for 15 minutes, whatever query string the address carries, and the delivery columns cost one query per weight band of the rates, not per piece.
- **Prices**: the feeds give the current price only. `compare_at_price` is not shown in the shop, so it is not sent as a sale; a sale price in a feed must also show on the product page.
- **Merchant Center**: set the handling time (1 to 2 days, `HANDLING_DAYS` in `shipping/selectors.py`) and the return policy in the account; Google takes the product category from the title and photo.

### Discord notifications

The `notifications` app posts store events to one Discord channel through a webhook. Create the webhook in Discord (Server Settings > Integrations > Webhooks), pick its channel, and put the URL in `.env` as `DISCORD_WEBHOOK_URL`; it is a secret, and an empty value turns everything off.

- **Events**: a paid order, a payment that needs a person (wrong amount, failed, paid after the order was canceled, paid a second time, refunded, a refund that failed, paid in Stripe but unknown to the store), a run of refused payments, a dispute, a contact message, a bounced email or one reported as spam, an email that will not be sent without a person (one message per kind of email per hour, so a provider that refuses everything does not bury the channel; the rest, and any email given up as too old, are in the admin's list of failed emails and the morning's count), a payment webhook that could not be applied (once, on its first failure), a review to moderate (orange at 1 or 2 stars), a finished or failed feed import, and the unpaid orders the sweep canceled, the first 15 listed with their totals. The server's own scripts post to the same webhook: a failed service, and each morning the traffic turned away.
- **A paid order** also says what its pieces and their delivery cost at the supplier and what is left of the total after that. That margin is before VAT: the total holds the VAT the store owes, the supplier's prices hold none. It is left out when a piece's cost was not known. A piece the order took the last of is marked "sold out now", and the customer is named only as a guest or an account with the number of their paid orders.
- **A feed import** also says how many stocks it left with none to sell and how many it brought back, how many items wait for a decision, and how long it took. It turns orange and lists the pieces when orders hold more of a piece than the feed still has, or the feed no longer lists it.
- **Every morning** at 06:00 UTC `send_daily_summary_task` posts the day before: orders paid, revenue, margin, checkouts left unpaid, and newsletter sign-ups and accounts with their totals, which have no message of their own. Above the figures it lists what waits for a person, each line linked to its list in the admin: paid orders not shipped and how old the oldest is, emails not sent in the last 7 days, webhooks not applied, payments to refund and reviews to moderate. It is orange when anything waits, and it is sent on an empty day too, so a morning without it means the task worker is not running.
- **A feed due for an import**: every morning at 06:05 UTC `suppliers.tasks.remind_stale_feeds_task` names each feed that has stock for sale and whose last successful import ended more than `SUPPLIER_FEED_STALE_DAYS` ago (7, in `config/settings.py`), or that never had one: "Feed dropshipping: 9 days since the last import", with the date of that import and the number of stocks for sale that hang on it. It comes again each morning until the feed is imported, and stops by itself then.
- **Email as well**: money for a canceled order, money that is not the order's total, a second payment of a paid order, a refund that failed, a paid payment the store does not have, a run of refused payments and a dispute that is open or lost are also emailed to `STORE_INBOX_EMAIL` by `payments.services`, since a Discord message is given up after five attempts.
- **Errors**: `notifications.handlers.DiscordHandler` sits on the root logger and sends every record at ERROR or above, except the `notifications` app's own, each kind at most once per 10 minutes from each process (production has three web processes and the worker). It names the logger, the exception class and the place, the view or task the error came through, and how many of its kind were held back since the last message, never the log line's arguments or the traceback. Logging with `extra={"discord": False}` skips it.
- **No personal data**: a message never holds a name, an email, an address or text a customer typed; it links to the admin instead. A provider's error text can hold an address, so a failed email or webhook names only the kind of email or the error's class.
- **Adding one**: write a `notify_*` function in the module of `notifications/services/` that fits its subject (`orders`, `payments`, `emails`, `feeds`, `summary`; `base` holds what they share), export it from the package's `__init__.py`, and call it from the service where the event happens. It is queued on commit and sent by `send_discord_message_task`, so Discord being down never affects the shop. A message about money (an order paid, a payment that needs a person, a dispute) is not even built where it is called: its `notify_*` queues a `post_*_task` with the row's id and the worker reads what the message needs, so a message that cannot be made never undoes a payment.
- **Links**: a headline links to its object in the admin; an order's pieces link to their shop pages, and a payment links to its order and to Stripe's dashboard.
- **Rate limit**: Discord allows a few messages per webhook every couple of seconds. When the allowance is spent or Discord answers 429, the task holds every message until the reset time Discord gives and queues them again, without losing any. An unreachable Discord is tried again after 1, 2, 3 and 4 minutes; after five attempts, or when Discord rejects the message itself, it is logged as a warning and dropped. The hold lives in the consumer's memory, which fits the single consumer. With `TASKS_IMMEDIATE` on there is no scheduler, so a held message is not sent.

### Journal

The journal is the store's blog: `blog/` lists the stories, `blog/topic/<slug>/` those of one topic and `blog/<slug>/` is one story. The models are in `content` (`Topic`, `Post`, `PostSection`); the pages are the `blog` app.

- **Writing**: a story is a post with sections, written in the admin. A section has an optional heading, text, an optional line set large after it, and an optional photo shown full width or beside its caption. Section text is plain text with a few marks, turned into HTML by `content.prose.to_html`: an empty line starts a paragraph, a block whose lines all start with a dash and a space is a list, and `**bold**`, `*italic*` and `[label](address)` work inside a line, the address being a path, `#…`, `http(s)://` or `mailto:`. Everything else is escaped.
- **Preview**: the post form shows the story beside it, as a phone or a desktop page. `content/static/content/post-preview.js` posts the form's fields to `blog/draft/preview/` half a second after a change. The view fills the admin's own forms, saves nothing and renders the story template. A photo that has not been uploaded yet is missing from it.
- **Publishing**: a post without a publish date is a draft, and one dated in the future is scheduled. Both are shown to signed-in staff only, so "View on site" works before a story is public.
- **Search**: `Post.search_vector` is a generated column over the title (A), the standfirst (B) and `body_text` (C), with a GIN index. `content.services.update_post_text` writes `body_text` and `reading_minutes` from the sections, and the admin calls it after every save. `content.selectors.search_posts` returns each matching story with the passage that matches. The field on the journal page searches while the visitor types, within the open topic.
- **Pieces**: the pieces picked on a story (`Post.products`, `product.posts` the other way) show as cards at its end, and a piece's page shows its three newest published stories under "In the Journal".
- **Finding it**: a story carries a canonical link, Open Graph tags and `BlogPosting` data. `sitemap.xml` lists the published stories and `blog/rss.xml` is their feed. Journal pages ask the browser to prefetch a story on hover and to animate the move between two journal pages; a browser that knows neither ignores them.

### Catalog admin

The catalog admin goes through the catalog services, so their rules hold there too. The checks run while the form is validated, so a broken rule shows on the form and nothing is saved:

- A category's parent is checked by `check_category_parent`, and a move is saved through `move_category`.
- Publish refuses a product without variants, a short description, a category or a photo, each with its own reason (`publish_product`). Rules apply when publishing, so a product published before them stays as it is.
- A changed slug of a product or category is kept through `remember_product_slug` and `remember_category_slug`.
- A product's and a variant's attribute values are checked as one set by `check_product_attribute_values` and `check_variant_attribute_values`, and saved through `set_product_attribute_values` and `set_variant_attribute_values`.
- The default variant is read-only in the forms; "Make this the default variant" on a variant's page calls `set_default_variant`. A variant's product cannot be changed once it exists.
- **A category's photos**: the page photo (4:5) is its tile on the home page and in menus. The banner of its page has two photos of its own, a panoramic one (14:5, such as 2048×731) for screens from 768 px and a tighter one (4:3) for phones; without them the banner shows the page photo. Both show the whole piece. In the panoramic one keep it in the middle, within about a third of the width, with plain background on both sides: the box is as tall as the photo and changes width with the screen, from square to nearly three times as wide as tall, so it crops the sides. The lead tile, first in the grid of a top-level category, shows the lead piece on an upright photo (2:3) with room below it for the caption. The home page's piece in focus likewise has an upright photo (4:5) and an optional landscape one (4:3) for screens from 1536 px.
- **Adult pieces**: `Product.is_adult` marks an erotic piece. `list_products` leaves it out, and with it the category and collection grids and their counts, search, the home page's picks, journal cards, related pieces and the sitemap; Meta's and TikTok's feeds drop it too. Its page still opens and sells by link, and the saved page keeps it (`list_products(with_adult=True)`). "Mark selected products as adult" and "Unmark…" in the product list call `set_products_adult`. `manage.py mark_adult_products [slug …] --dry-run` lists the products whose name or description says erotic, phallus, oral, threesome or sex, plus the slugs given; without `--dry-run` it marks them. Run it again after an import brings new pieces.

## Guidelines

- Business logic goes in `services.py` as plain keyword-only functions. Views stay thin: read input, call a service or selector, render.
- Services never take `request`. Views never apply business rules or compute totals.
- Forms check shape and type; services check business rules.
- A broken business rule raises a named exception from the app's `exceptions.py`, such as `QuantityUnavailableError(available=2, variant=variant)`. They subclass `common.exceptions.BusinessError`, which is a `ValidationError`, so forms and the admin handle them unchanged. Catch the named class for one case, `BusinessError` for any.
- Prices and totals come from `get_cart_summary` and `get_cart_totals` on the server, never from the browser.
- Calls to outside systems such as Stripe or an email provider run outside database transactions; queue them with `enqueue_on_commit`.
- A JSON call to an outside service goes through `common.http.post_json`, which raises `OutboundError` with `is_transient`: a timeout, a broken connection, a rate limit or a server error may pass and is tried again; any other refusal is not.
- Keep `services.py` one file until it is hard to navigate, then make it a `services/` package split by flow and re-export from `__init__.py`.
- Presentation apps import from domain apps, never the other way round, and not from each other.
- Use function views. A page that HTMX also updates in place returns its fragment through `render_page`.
- A fragment used by one page is a `{% partialdef %}` in that page's template; one used by several goes in `templates/<app>/partials/`.
- Icons are symbols in `common/static/common/icons.svg`, used with `{% icon "name" %}`.
- Template filters live where their subject does: `money` and `without_article` in `common` (`{% load formats %}`), the ones that describe a piece, such as `variant_specs`, `specs` and `names`, in `catalog` (`{% load pieces %}`). `{% load shop %}` gives a storefront template all of them plus its own; a domain app's template, such as an order email, loads the first two and never `shop`.
- An uploaded photo is an `image_field()` with a `Renditions` attribute beside it, which keeps AVIF, WebP and JPEG copies; templates render it with `common/partials/picture.html`.
- A product photo is a cut-out on a plain background unless `is_styled` is set. Cut-outs sit padded on a muted tile and are drawn to scale on the product page; styled photos fill their tile, and a product that has any shows only those in its gallery.
- The wording of the legal and help pages is data in `shop/copy/legal.py` and `shop/copy/help.py`, each legal text with the date it last changed; `shop/views/legal.py` and `help.py` only hand it to the templates. Terms, privacy and cookies share `shop/pages/legal.html`: a section is a `title` with `paragraphs`, and may add `rows` (a `term` and a `text`, for lists a reader scans) and `notes` that follow them. Each outside company is a constant at the top of `legal.py` that links its name to its own privacy page; name a new one the same way. They say what the code does: after a change to a cookie, a retention period, a sweep or an outside service, update them and their date. It stays in git, so the version that applied on an order's date can be found.
- An email address is stored in lowercase: pass it through `common.emails.normalize_email` where it is written (`User.email`, `Order.email`, `OutboundEmail.to`, subscribers, vouchers) and where it is looked up, and match it exactly so the column's index serves the query. An admin form that edits one sets `formfield_overrides = NORMALIZED_EMAILS` (`common/forms.py`).
- A fact the code acts on later is a column, not the text of an event: why an order was canceled is `Order.cancel_reason`, and when its cart was given back is `Order.cart_restored_at`. The timeline's messages are for people.
- URL paths use full words: `product/`, `category/`.
- No code comments, except the line that says what a CSS token is for; public functions get a short Google-style docstring.
- Run `make format` before committing; change formatting rules in the project settings, not in your editor.

## Front end

Pages are rendered on the server. HTMX swaps parts of them, and JavaScript only adds what the browser lacks, such as opening a drawer or locking the scroll. Prices, counts and lists always come from the server. Buying works without JavaScript: every form that changes the cart carries `method`, `action` and the CSRF token besides its `hx-post`.

`base.html` asks the browser to prefetch product and category pages on hover. A prefetched page sends no server copy of its ad event, since the visitor may never open it; the browser copy still fires once it is shown.

### Styles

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
| `panel`, `notice` | A white bordered box; a message with a coloured left edge (`notice-warning`, `notice-destructive`). |

- The class holds its states: hover, disabled (`disabled` or `aria-disabled="true"`), loading (inside a form that HTMX is submitting) and current (`aria-current`). Do not write them again where the class is used.
- The focus ring is global: bronze on light surfaces, gold inside `bg-inverse`. An element flush with an edge adds `focus-visible:-outline-offset-2` and nothing else.
- Layout goes beside the class as utilities (`btn btn-primary mt-8 w-full`). A utility always wins over a class from the components layer, also over its hover and focus rules. That is why the `link` family, `link-draw` aside, is defined with `@utility` instead: its hover colour has to win over a text colour on the same element.
- HTML emails cannot use the stylesheet. Their inline hex values are the same tokens; change both together.

### JavaScript

Sources are in `shop/assets/shop/js/`, bundled by esbuild from `app.js`.

| Folder | Holds |
|---|---|
| `core/` | `mount.js`, the component registry; `events.js`, with `delegate` and `emit`; `page-lock.js`, the scroll lock; `fields.js`, the field error messages that `components/validate.js` shows; `storage.js`, browser storage that never throws; `consent.js`, the visitor's answer in the `consent` cookie; `analytics.js` and `pixels.js`, which report events to PostHog and the ad platforms. |
| `components/` | One behaviour per file. |

- A component is `export function rooms(element, { signal })`, registered in `app.js` with the selector it mounts on: `register("[data-rooms]", rooms)`.
- `mount` runs a component once for each matching element, on page load and after every HTMX swap, and aborts `signal` when the element leaves the page. Pass `{ signal }` to every listener on `document`, `window` or a media query, so the listener goes with the element.
- Find elements by `data-*` attributes, never by class. Keep state in `data-*` or ARIA attributes, such as `data-open` and `aria-expanded`, and style it with Tailwind variants.
- Lock the page with `lockPage(owner, { inert, signal })` and `unlockPage(owner)`. Never set `overflow` or `inert` on the page directly. With `inert`, everything outside the owner becomes inert, at every level, so a sheet inside the page (the phone filters) is as modal as a drawer. A morph swap drops the `inert` it set inside the swapped region, so call `lockPage` again after one, as `filters.js` does.
- **Saved pieces**: `components/saved.js` keeps two lists of product ids in `localStorage`: `saved-pieces` (the Save button on a product page, up to 50) and `viewed-pieces` (each product page opened, the last 12). The header's Saved link counts the first; `saved/` asks the server for both lists' cards, so prices and stock are current. Nothing leaves the browser except those ids on that request.
- **Photo viewer**: `components/viewer.js` builds each slide from the gallery photo's own `<picture>`, so it loads the AVIF or WebP rendition the screen needs, never the original. A click, double tap, pinch or the Zoom button zooms up to 4×, the arrow keys pan while zoomed, and the slide's `sizes` grows with the zoom so the browser fetches a wider rendition.
- **Content-Security-Policy**: pages carry a report-only policy, `SECURE_CSP_REPORT_ONLY` in settings, so the browser's console names what it would block and nothing is blocked yet. An inline `<script>` takes `nonce="{{ csp_nonce }}"`, and a script loaded from a new outside host has to be listed under `script-src`. Move the policy to `SECURE_CSP` once the console stays quiet on the home, product, checkout and account pages with every pixel on.
- Components talk through DOM events, not through each other's variables. The server can send one too: see `cart:open` below.

### HTMX

HTMX 4 is copied to `static_build/vendor/htmx.js` by `npm run vendor`.

- Attributes are not inherited: write `hx-target:inherited` on a parent that sets it for its children.
- A region HTMX swaps is a `{% partialdef %}` returned through `render_page`. A view that serves several picks one with `fragment_target(request)`.
- Swap a region that holds form controls or open panels with `innerMorph`, so focus and scroll stay. The region's own element, such as `#listing` or `#cart`, is never replaced; the partial holds what is inside it. An attribute the browser sets, such as `open`, must be listed under `morphIgnore` in `base.html`, or the morph removes it. A morph leaves a ticked box ticked; `components/filters.js` shows how to follow the server.
- A second region in the same response is an `<hx-partial hx-target="…">`. A single element that lives elsewhere on the page, such as the header's cart button, travels in the response with `hx-swap-oob`; a page without that element ignores it.
- A view tells the page that something happened with the `HX-Trigger` header, aimed at `body` so the event arrives even when the clicked element was swapped away: `cart:change` after every change to the cart, `cart:open` to open the drawer, set with `common.htmx.add_trigger`. Listen in a component, or in a template with `hx-trigger="cart:change from:body"`.
- A 4xx or 5xx response is never swapped in (`noSwap` in `base.html`). Show a broken business rule in a 200 response; `components/cart.js` shows how to react to a failed request.
- Do not put `hx-disable` on a button whose `disabled` the server renders: HTMX enables it again after the request. Drop double clicks with `hx-sync="…:drop"`.
- A link that swaps a region is a plain `<a href>` under an `hx-boost:inherited="true"` parent, so it works without JavaScript. Do not boost a parent that also holds links to other pages.
- The view sends the URL to show with `HX-Push-Url` or `HX-Replace-Url`.
- Event names are colon-separated, such as `htmx:after:swap`. A GET started by an element inside a form does not send the form's fields; add `hx-include="closest form"`.
- Before a POST from a form, htmx runs `reportValidity()` on the form and on every field it pulls in with `hx-include`, and silently sends nothing when one fails. A form that includes a required field of another form, as the checkout's discount box includes `#shipping_country`, needs `novalidate`.
