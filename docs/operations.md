# Operations

The work of filling the catalogue: reviewing supplier items, enlarging photos, writing product copy, filing and tagging products, and moving it all between development and production.

## Supplier items

A feed import writes supplier items, one per SKU, and nothing else. A product exists only for an item that was accepted, so the catalogue holds what the store chose to sell.

```sh
uv run python manage.py import_supplier_feed dropshipping feed.xml            # items, and the stock and prices of accepted ones
uv run python manage.py import_supplier_feed dropshipping feed.xml --dry-run  # the same, rolled back
```

- **Importing**: each row makes or updates a `SupplierItem` with the supplier's name, cost, stock, size and photo address. A SKU in two feeds of one supplier belongs to the feed with the better `priority`. A row that leaves the feed is deactivated, never deleted. When a file would deactivate more than 20% of a feed's items, the run fails and deactivates nothing unless `--force` is given; the new and changed rows it read before that stay. A file that is not valid XML fails the run too, with the line and column of the fault; it deactivates nothing, and only the full batches of 500 rows read before the fault stay. A row without a SKU or a cost, or with a SKU longer than 64 characters, is counted as invalid and left out. For an item that has a product, the import also updates its stock row and re-prices its variant while the price is still the one the feed gave. A feed price more than 50% away from the last one is held: the variant keeps its price, the stock keeps the last feed price, and every import lists it under the run's price warnings until the feed comes back or someone edits the price by hand.
- **Reviewing**: the admin lists them under Suppliers > Supplier items with the supplier's photo, cost, shop price and stock. Set Status on the rows and save the page, or tick rows and run an action. Running an action discards dropdown changes that were not saved yet.
- **Reviewing one at a time**: "Review one at a time" on that list opens a full-screen page (`/admin/suppliers/supplieritem/review/`) with one item's photo, shop price, size, stock and cost. `A` accepts, `R` rejects, `S` skips, `Z` undoes the last decision, `O` opens the supplier's photo and the arrow keys move without deciding; each decision is saved at once and the next item shows without waiting for it. The strip along the bottom holds the items just decided and the ones coming up, and a click on one opens it again. The filters choose stock, feed, shop price band and status, and start at undecided items in stock. Undoing an accept deletes the product it made. A decision the rules refuse is marked on the strip, with the reason in the line above it. The page is three views on `SupplierItemAdmin`, with `suppliers/static/suppliers/review.js` and `review.css`.
- **Accepting** makes an unpublished product with a default variant and a stock row, and queues the photo download. The product is then ready for `make upscale` and `make describe`, and can be published in the catalog admin once it has a description, a category and a photo.
- **Rejecting** marks the item. A product that is still as accepting made it (never published, no description, one variant) is deleted with it; any other product has to be deleted under Products first, so a dropdown never destroys written copy. Photo files are never deleted.
- **Later imports** never make a product for an undecided or rejected item. An item already has a product when a stock row carried its SKU before the item existed; it then counts as accepted if that product was ever published.
- **Worker**: with `TASKS_IMMEDIATE` on, every accepted row downloads its photo and makes its renditions inside the admin request. To accept a page at once, set `TASKS_IMMEDIATE=False` and run `make worker`.

## Image upscaling

`upscale_product_images` enlarges product photos to 2000 px on their longer side with Real-ESRGAN x4plus. It needs an NVIDIA GPU and the `upscale` dependency group (PyTorch and spandrel), which a plain `uv sync` leaves out:

```sh
make upscale ARGS="--sku TBB-148"  # the photos of one product
make upscale                       # every photo, published products first
make upscale-renditions            # the wide renditions of photos that were already large
```

`make upscale` runs `uv run --group upscale python manage.py upscale_product_images` and passes `ARGS` on. The first run downloads the model weights (64 MB) into torch's cache and checks their hash. A photo takes about 5 seconds on an RTX 2080. Other options: `--published`, `--limit` and `--force`, which enlarges again from the originals.

The enlarged file replaces the product photo, and the photo it replaces is kept as `ProductImage.original`. Nothing is deleted, so the command is safe to stop and run again, and old files and their renditions stay where sent emails link to them. Photos already 2000 px or more are skipped. A photo uploaded in the admin over an enlarged one counts as new.

`UPSCALE_PROVIDER` picks the provider. `ai.providers.resize.ResizeProvider` is a plain resize for trying the flow without a GPU; it only runs with `DEBUG` on.

## Product copy

`describe_products` shows each product's photo to a language model, which writes the name, the one-line description, the long description (two or three paragraphs for "About the piece") and the photo's alt text, and picks the category and the attribute values. An accepted supplier item becomes a product with the supplier's name and nothing else, so this is the step between accepting and publishing. It publishes nothing. The long description shows on the product page under "About the piece", after the one-line description; a product that has a story shows the story in a dark band below instead. The command needs `ANTHROPIC_API_KEY`, or the `claude` command when the provider is the headless one below:

```sh
make describe ARGS="--sku TBB-148 --dry-run"  # print what would be written for one product
make describe ARGS="--limit 20"               # write the next 20
make describe                                 # every unpublished product that was not written yet
make describe ARGS="--gaps material"          # written products not published yet that still have no material
```

One line is printed per product, then the totals: tokens used, how many products fitted no category, and what the model looked for and did not find on your lists. With the lists of the seed file the question about a product is about 37,000 characters long, roughly 9,000 tokens, plus the photo. Most of it is the filing rules, which are the same for every product. The answer takes about 900 tokens. Other options: `--published` (only published products; without it or `--sku`, only unpublished ones), `--force` (also products written before, replacing what they have), `--workers` (requests at once, 4 by default) and `--skip` (leave out that many products from the start). A product that fails or is refused stays unwritten and is tried again on the next run; the last lines name it, ready to paste as `--sku`. Five failures in a row stop the run. A run with `--force` takes every product again, so carry one that stopped on with `--skip` and the number on the last line that succeeded: after `[900/1688]`, `--skip 900`.

What a run may change:

- **Name and slug**: only on a product that was never published, and only while its name is still the one it arrived with. The supplier's name is kept as `Product.original_name`, and later runs read it from there. With `--force` the name of any never-published product is written again.
- **Description, long description, category, attribute values**: filled where empty; `--force` replaces them.
- **Alt text**: replaced while it is still a name of the product, which is what the image download writes; `--force` always replaces it.
- `Product.writer` records what wrote the copy. `--gaps` only fills, so edits made by hand stay.

The model chooses from what the catalogue has. The category is one of the active categories without active subcategories, so a new product lands in a subcategory such as Sculptures > Birds. A filterable attribute (Kind of piece, Subject, Material, Colour) is a fixed list of its values, and the model never adds to it; of a multi-select one it may choose several, such as a horse and a man. An attribute that is not filterable (Finish) is free text, stored as a value of that attribute. An attribute added to the product type is filled on the next run for products not written yet; for written ones, run `--gaps` with its slug. The rules of voice and of what may be claimed are in `ai/prompts.py`, in blocks that the commands below share; the material always comes from the supplier's name, never from the photo.

What belongs where is written beside the lists. A category, an attribute and an attribute value each have a `rule`: what belongs there and what goes elsewhere, never shown in the shop. The model reads them with the lists (`ai/selectors.py`):

- **Category**: its rule follows its name; without one, its description does. The rule of a theme stands once, before its first subcategory, and says how to choose among them. That is where the order of the questions for Sculptures is kept.
- **Attribute**: what it says about a piece and how many values it takes.
- **Value**: when a piece gets it. Values with the same `group`, such as the birds among the subjects, are listed together, so keep them side by side in the order.
- **Where to change one**: in `catalog/seed/structure.json`, then run `seed_catalog --update`. A rule changed in the admin works at once, but the next `--update` replaces it where the file has a rule for that row, so change the file too. Where the file has none, it stays until you clear it.

The model sees the photo from before any enlarging, at most 1,024 px, because an enlarged photo costs about six times as many tokens and shows nothing more. So `make describe` runs before or after `make upscale`.

`TEXT_PROVIDER` picks the provider, `TEXT_MODEL` its model (`claude-opus-5-6`) and `TEXT_EFFORT` how hard it thinks before it answers: `low` (the default, enough for filing and tags), `medium`, `high`, `xhigh` or `max`. An answer may take ten minutes before it counts as failed. There are three providers:

- `ai.providers.anthropic.AnthropicProvider` (the default) calls Anthropic's API with `ANTHROPIC_API_KEY`.
- `ai.providers.claude_code.ClaudeCodeProvider` asks the same model through the Claude Code command line, for a machine where `claude` is installed and logged in. It needs no key and never uses one: `ANTHROPIC_API_KEY` is kept from the command, so a run is counted against the login's plan and its usage limits. Each product is one `claude -p` call that loads no tools, settings or MCP servers and stores no session; the answer comes back in the same shape, so every command works unchanged and `Product.writer` records the same model. A run that reaches the plan's limit fails product by product and stops after five; run it again later to carry on.
- `ai.providers.placeholder.PlaceholderProvider` writes stock text without calling anything, for trying the flow without a key; it only runs with `DEBUG` on.

Another provider is one class with an `answer` method in `ai/providers/`.

## Writing the texts again

`rewrite_products` has the model write only the texts of published pieces again: the one-line description, the long description and the photo's alt text. It neither asks for nor changes a name, an address, a category or a filter value, which `make describe` with `--force` would.

```sh
make rewrite ARGS="--sku TBB-148 --dry-run"   # print the new texts of one piece, save nothing
make rewrite ARGS="--limit 30 --dry-run"      # the first 30
make rewrite                                  # every published piece, oldest first
make rewrite ARGS="--skip 800"                # carry on a run that stopped after 800
```

- **Briefs**: `ai/seed/briefs.json` holds, by SKU, what someone found out about a piece before the run: the phrase its page should be found by (`lead`), other phrases people search with (`also`), details, background, a place, what must not be claimed (`avoid`) and the angle of the text. No two pieces have the same lead phrase, and none has the phrase of a list page, so that the shop's own pages do not compete in search. Keep it so when you add one. A piece without a brief is written from its photo and names alone, and the totals count it.
- **Against sameness**: the model is also shown how the texts saved last in the same category begin, and how the last 24 texts saved in the whole shop end, and told to begin and end otherwise. Nothing about it is listed by hand: a habit that creeps in during a run is seen by the next pieces.
- **What is checked** (`ai.services.read_product_texts`): a word the shop never writes ("ornament", "Murano", "antique", "Tiffany" without "-style"), hand work the supplier's name does not mention, or a measurement makes the answer unusable. A wrong length, a missing word of the lead phrase, "you", a dash or an exclamation mark is a remark. Either way the model gets one second try with the list of faults. What is unusable then counts as failed and the old texts stay; what still has a remark is saved, with the remark under its line after a `!`.
- **Going live**: with the next `make push`. A push keeps a piece whose copy changed on production since this machine last saw it, and `correct_catalogue` on the server is such a change. So after a release with corrections, run `make push` once before writing texts again: both sides then read the same, and the push of the new texts goes through. When the texts were written first, the pieces listed as kept need `make push ARGS="--force"`, which also replaces texts edited on production by hand.

## Filing again

`refile_products` has the same model choose a product's category or its values of a filter again, and replaces what the product has. Use it after the categories or a filter's list changed: a theme got subcategories, a filter got new values, or an attribute became a filter. The copy, the name and everything not named stay.

```sh
make refile ARGS="category --sku TBB-148 --dry-run"                     # print what would change for one product
make refile ARGS="category kind subject --limit 30 --dry-run"
make refile ARGS="category kind subject material colour style outdoors sold-as"  # every product, all of its filing
make refile ARGS="subject --skip 800"                                   # carry on a run that stopped after 800
```

- **What to name**: `category`, or the slug of a filterable attribute. Only the named parts are asked for, and the model is not shown what the product has of them, so each is chosen afresh; the other parts are shown to it as they are on file.
- **Which products**: every product with a photo that is published or was written, oldest first. `--sku`, `--limit`, `--skip`, `--dry-run` and `--workers` work as for `make describe`.
- **What a run changes**: the category when the model found one, and for each named attribute the full set of its values, which may become empty. A product whose answer is what it has is left untouched. One line per product says what changed, such as `lamps → candle-holders; subject: - → Owls`, and the totals list what the model looked for and did not find on your lists.
- **Lists first**: the model only chooses from the values an attribute has. Add the new ones, with their rules, before a run, and take away the ones it should stop using with "Take selected values off their products and delete them" under Catalog > Attribute values (`delete_attribute_values`), which also works for a value in use. `seed_catalog --update` brings the categories and lists to what the seed file says, and the two retire options take the old ones away (see [Setup](setup.md)).
- The question for all eight parts is a little shorter than that of `make describe`, and the answer much shorter; fewer parts cost less. The totals of a run with `--limit` show what it takes. Published products change at once on this machine and on production with the next `make push`; run `manage.py count_pages` after a large run, or the menus follow in the night.

## Tags

A tag is a label on a product for your own use: to find pieces, to see what the range holds, and to try out an idea before it becomes a filter or a collection. No page of the shop reads tags. The `tagging` app keeps them: a `Tag` has a kind and a name, and a `ProductTag` says who gave it to a product, the model or staff.

```sh
make tag ARGS="--sku TBB-148 --dry-run"   # print the tags the model would give one product
make tag ARGS="--limit 30"                # tag the next 30
make tag                                  # every product the model has not tagged yet
make tag ARGS="--force"                   # tag again, replacing the model's tags and keeping yours
```

- **Kinds**: material, subject, object, style, theme, colour and use are filled by the model, at most five a kind; note is for labels of your own, such as "christmas window" or "hero". The model writes them in its own words, lower case and singular, and is shown the 60 most used tags of each kind so that it uses the same word for the same thing. The rules are `TAG_INSTRUCTIONS` in `ai/prompts.py`. A product costs about 3,700 input and 800 output tokens.
- **Looking**: Tagging > Tags lists every tag with its kind and the number of products that carry it; the number opens those products. Filter by kind or by "in use". A product's own page lists its tags at the bottom, where one can be added or removed.
- **Tagging by hand**: in the product list, tick products, type a name in the box beside the action menu and run "Add the tag named in the box" or "Take off the tag named in the box". Plain text is a note; `style: art deco` names another kind. The list's tag filter offers the notes in use.
- **Merging**: tick tags, type the one to keep and run "Merge into the tag named in the box". Their products move to it and the others are deleted, so it also renames a tag. A product that you gave one of them keeps it as given by you. Give the kind as well when the ticked tags are of several kinds.
- **From a tag to a filter**: "Use as a filter value" gives the tag's products a value of the attribute whose slug is the tag's kind: the value named in the box, such as `Horses` for the tags horse, stallion and foal, or one named like the tag. A value that is not on the list yet is added at its end. Products whose product type lacks the attribute are left out, and so is a product that already has a value of an attribute that takes only one.
- **From a tag to a collection**: "Make a collection, or add new products to it" makes an unpublished collection named after the tag, or adds the tag's new products to the one with its slug, as pinned pieces. Publish it under Catalog > Collections. A new piece does not join it by itself, as it does a collection with a line, so a lasting page needs a filter value or a line.
- **In code**: `Product.objects.filter(tags__kind="note", tags__slug="hero")`; both directions are indexed. Writes go through `tagging.services`.
- Tags travel with `make push` and come back with `make pull`.

## Correcting the catalogue

`make push` never changes the name, address, weight or publish state of a published piece, so a correction of one is made on each side. `correct_catalogue` makes the corrections that `catalog/seed/corrections.json` and `catalog/seed/names.json` list by SKU, the same way on this machine and on the server. The seed commands run between its first two steps:

```sh
uv run python manage.py correct_catalogue --rename --dry-run   # print what would change, save nothing
uv run python manage.py correct_catalogue --rename             # the filter value, collection, tag and search entry that get another name
uv run python manage.py seed_catalog --update
uv run python manage.py seed_collections --update
uv run python manage.py seed_search_words --update
uv run python manage.py correct_catalogue --pieces             # names, addresses, texts, weights, sizes, filing, photos, and pieces to take off the shop
uv run python manage.py correct_catalogue --names              # names.json: a name of its own for every piece, its family, and the address made from that name
```

- **What it changes**: only a value that is still the old one the file gives under `from`. A value someone edited since is printed as kept and left alone, and one that is already right is counted as such, so a second run changes nothing. Each step is one transaction: when it fails, nothing of it is saved. It ends with the counts per kind of correction, and `--pieces` counts the pages again.
- **Addresses**: a piece or a collection that gets another one keeps a redirect from the old. An address that another piece has or had is listed as kept.
- **Order**: `--rename` stops when a seed command already made the new filter value or collection beside the old one. `--pieces` stops when a filter value it gives does not exist yet. `--names` starts from the names that `--pieces` gives, so it runs last; after it, `--pieces` lists the pieces that got a second name as kept.
- **Photos**: a corrected photo is in `catalog/seed/photos/` under the name it has in storage, so both sides show the same file. The replaced file stays in `media/`.
- **Taking a piece off the shop** depends on its name: once it has another name, a run leaves it published. With `replaced_by`, the SKU of the piece that stays, its address leads to that piece.
- **With a push**: correct both sides before the next `make push`. A push then sends the corrected pieces once, and production, which reads the same, changes nothing. While only production is corrected, a push of a piece that also changed here is listed as kept; `--force` would put the old texts back. While only this machine is corrected, a push makes the new filter value on production, and `--rename` stops there. A supplier import does not touch any of these values.

## Pushing to production

The review, the GPU and the copy trials are on a development machine, so finished work is pushed to production over HTTPS: the decision on each supplier item, and the copy and photos of the accepted items' products. Nothing is published by a push; that stays a step in production's admin. Stories of the Journal are never sent: they are written in production's admin, and a draft made elsewhere gets there as a file (see [Drafts as files](flows.md#drafts-as-files)).

Make a token and put it in both `.env` files: as `TRANSFER_TOKEN` on production, which accepts pushes only while it is set, and as `TRANSFER_REMOTE_TOKEN` next to `TRANSFER_REMOTE_URL` (`https://…`) on the machine that pushes.

```sh
python -c "import secrets; print(secrets.token_urlsafe(48))"                # a token
uv run python manage.py import_supplier_feed dropshipping feed.xml --push   # import here, then send the same file
make push ARGS="--dry-run"                                                  # what would be sent
make push                                                                   # send it
make push ARGS="--sku TBB-148 --force"                                      # one item, replacing what production has
```

Production must already have the supplier, its feeds, the product type with its attributes and the categories, with the same code and slugs; a push matches rows by those, never by id. `--push` sends the feed file once the import here succeeded, and production imports it in its worker and reports to its run list and Discord.

- **What is sent**: rejected items, and accepted items whose product has a description (`--unwritten` adds the others, `--sku` picks one whatever it has). A product's name, both descriptions, writer, category, attribute values, tags, and its photos with their alt text and order. Prices, stock, sizes, tiers, the publish state and stories are not sent; production takes prices and stock from its own feed import, and tiers are set in its admin.
- **Only changes**: both sides keep a digest of what a push or a pull last carried in `SupplierItem.pushed_digest`. The sending side skips an item that did not change since production applied it or it was pulled; `--all` sends everything again.
- **Edits on production stay**: an item whose decision, copy, photos or tags changed on production since this machine last saw it is left as it is and listed as kept; `--force` replaces it. A pull and a push both count as seeing it: `SupplierItem.base_digest` holds the digest of production's copy at that moment, a push sends it along, and production compares. So with two development machines the second never replaces what the first one pushed; it has to pull first. An item this machine never saw is held to the last push from any machine. Publishing is not such a change. A product that was published keeps its name, as with `describe_products`. A rejection never deletes a product: while production has one for the item, the item is kept, with `--force` too; delete the product there first.
- **Photos** have the same file name on both sides and are stored as they were sent, so nothing is encoded twice. A file goes up once, when production asks for it, and production's worker makes the renditions. A photo that left the product on the sending side leaves its gallery on production; the file stays. Tags are replaced the same way: production's product ends up with exactly the tags sent.
- **Gaps**: a category or attribute production lacks is listed as incomplete, the rest is applied, and the item is sent again by the next push.
- **What the token allows**: marking items, making unpublished products from production's own items, writing copy and photos, queueing a feed import, and replacing the highlights below. It cannot publish, delete a product or a file, or read orders, customers or prices. A photo must be a JPEG, PNG or WebP of at most 20 MB and 2048 px (2560 px for the hero) under a `catalog/productimage/`, `catalog/category/`, `content/hero/`, `content/spotlight/`, `content/selectedpiece/`, `content/room/` or `content/piecepair/` name; a feed file at most 50 MB, kept in `feed-uploads/` until it is imported.
- **On the server**: serve `transfer/` over HTTPS only (plain HTTP is refused unless `DEBUG` is on), allow request bodies of 50 MB there (nginx: `client_max_body_size`), and give the web process and the worker the same `media/` and `feed-uploads/` folders. The system checks `transfer.E001` and `transfer.E002` fail for a token under 32 characters or a remote that is not HTTPS (localhost aside). If the token leaks, replace it in `.env` and restart.

### Highlights

The photos and texts that present the themes are made on a development machine too, and `make push-highlights` makes production show the same ones. It uses the same token and settings.

```sh
make push-highlights ARGS="--dry-run"    # the rows that differ
make push-highlights                     # send them, then wait until production shows them
```

- **What is sent**: of every category its headline, description, line and link label in the menus, note band, page photo, banner photos, lead piece and lead photo, with their alt texts; and of the home page the active heroes with their order, the active piece in focus, the selected pieces, the rooms, the active pairs of Now you choose and the pieces of Good company, with all their texts and photos. Rows are matched by category slug, by the SKU of a piece, by the title of a hero or a room, and by the question of a pair with its two pieces.
- **This machine decides**: unlike `make push`, edits made on production to those rows are replaced, and a selected piece or room that production has and this machine lacks is removed there. A category only production has is left alone, and so are its heroes and piece in focus while this machine has no active one. Names, slugs, the tree and the publish state of anything are never touched.
- **Heroes**: the active heroes are the slides of the home page's hero, in the order the admin gives them, at most seven; one active hero shows as a plain photo, without the slider. A push switches a hero with the same title on and updates it, creates the ones production lacks, and switches off, never deletes, an active hero this machine does not have. A hero whose title changed counts as a new one. A hero whose piece production lacks keeps showing without its caption.
- **Pairs and votes**: a pair with the same question and the same two pieces is updated and keeps its votes. Any other active pair there is switched off, never deleted. The votes are never sent, and `make pull` does not fetch them. Production cuts the pieces out itself, which takes its worker a few minutes; until then a pair or a piece of Good company is not shown.
- **First deploy of the slides**: until then the home page showed only the newest active hero. From this version every active hero is a slide, the oldest first while they share an order, so switch off the heroes that should not show, or give them an order, in production's admin right after deploying.
- **Same version on both sides**: the two sides must hold the same sections with the same fields, and the command stops and says so when they do not. The hero slides changed them (one hero became a list of heroes), and so did the menu texts of a category, the collection of a room, and the pairs and Good company, so deploy production before the next `make push-highlights`.
- **Gaps**: a category, collection or piece production lacks is left out and listed; the rest is applied. Collections are not sent: they come from `seed_collections`, on either side.
- **How**: the command prints what differs, sends the bundle, uploads the photo files production asks for, and sends it again. Production's worker makes every size of the new photos and only then writes all rows in one transaction, so a page never names a photo that is not there yet. The command waits until production reads the same (`--wait SECONDS`, 900 unless given), through a restart or a request that fails meanwhile, and fails with what still differs otherwise.
- **Before a pull**: `make pull` does not look for highlights that were not pushed, and replaces them with production's. Run `make push-highlights` first.

## Pulling from production

`make pull` replaces the local database's content with production's and fetches its photos, over SSH. Nothing about customers, orders or accounts leaves the server.

```sh
make pull                                    # dump, photos, restore, swap
make pull ARGS="--undo"                      # back to the database from before; again to return
make pull ARGS="--file dumps/content.tar"    # load an earlier dump; contacts no server, copies no photos
make pull ARGS="--skip-media"                # the database only
make pull ARGS="--force"                     # even with work that was not pushed; deletes waiting tasks
```

It needs `DEBUG` on, the compose database running, `ssh` and `rsync` on this machine, and `TRANSFER_SSH_HOST` in `.env` (`sammy@SERVER_IP`; a name from `~/.ssh/config` works too). `TRANSFER_SSH_PATH` is the project's folder on the server, `/home/sammy/ecommerce` unless you set another. The server needs `rsync` and code that has `dump_content`.

- **What comes**: every table listed in `transfer.selectors.CONTENT_MODELS`: the catalogue with its tiers and tags, page content, the Journal with its drafts and photos, shipping, and the suppliers with their feeds, sync runs, stock and items. Beside it, in part: stock changes made by imports and by hand, without the account that made them; vouchers that are not tied to an address; and published reviews, under made-up names and on one canceled stand-in order. Ids stay the same, except those of reviews.
- **What stays**: every other table arrives with its structure only, so a table added later is empty until someone lists its model. Never list one that holds data about a customer, an order or an account. The id counters do come along, so a dump shows how many orders and accounts there were.
- **Photos**: all of `media/`, with the generated sizes, so nothing is rendered again. Only new and changed files are fetched, and no local file is ever deleted. After a change to the sizes in the code, run `generateimages`.
- **The steps**: the server dumps in one database snapshot, which it refuses while a supplier import is running there; the dump is kept as `dumps/content.tar`, and it is restored into a new database, `ecommerce_incoming`. That one is migrated to this checkout, its stock held by orders is released, and it gets an admin account (`admin`, password `admin`). Only then does it take the place of `ecommerce`, which becomes `ecommerce_previous`. When any step fails, the local database is as it was; a run stopped after the swap says so, and `--undo` goes back.
- **Work that would be lost**: a pull stops and lists the supplier items whose decision, copy or photos production does not have, and stops while tasks wait for the worker, since they name rows by id. Send the items with `make push` (`--unwritten` for products without a description); a decision taken back to undecided is never sent, so only `--force` gets past it. It only warns about other rows saved since the last pull, such as stories, collections and prices, because a push never sends those; the first pull has nothing to compare with and gives no such warning. Those rows are then in `ecommerce_previous`, until the next pull replaces that.
- **Originals**: a photo from before it was enlarged exists only on the machine that enlarged it. A pull keeps the link to it there.
- **Migrations**: a branch with newer migrations works, once `migrate` has run here; before that a pull cannot look for work that would be lost, and stops unless `--force` is given. A checkout that lacks one of production's is told to `git pull` first.
- **Afterwards** restart `runserver` and the worker, which remember ids and addresses.
- **The dump is confidential**: it has the suppliers' prices and email addresses. `dumps/` is open to its owner only and not in git.
