up:
	docker compose up -d

down:
	docker compose down

clean-volumes:
	docker compose down -v

format:
	uv run ruff format .
	-git ls-files -z -co --exclude-standard '*.html' | xargs -0 uv run djlint --reformat --quiet
	npx prettier --write "**/*.js"

check-format:
	uv run ruff format --check .
	git ls-files -z -co --exclude-standard '*.html' | xargs -0 uv run djlint --check --quiet
	npx prettier --check "**/*.js"

setup-dev: up
	uv sync
	test -f .env || { cp .env.example .env && sed -i "s|^DJANGO_SECRET_KEY=$$|DJANGO_SECRET_KEY=$$(uv run python -c 'import secrets; print(secrets.token_urlsafe(50))')|" .env; }
	until docker compose exec -T db pg_isready -h 127.0.0.1 -q; do sleep 1; done
	uv run python manage.py migrate

build:
	npm run build

clean-logs:
	for file in logs/*.log; do : > "$$file"; done

worker:
	uv run python manage.py run_huey

upscale:
	uv run --group upscale python manage.py upscale_product_images $(ARGS)

upscale-renditions:
	uv run python manage.py generateimages catalog:productimage

describe:
	uv run python manage.py describe_products $(ARGS)

rewrite:
	uv run python manage.py rewrite_products $(ARGS)

refile:
	uv run python manage.py refile_products $(ARGS)

tag:
	uv run python manage.py tag_products $(ARGS)

push:
	uv run python manage.py push_supplier_items $(ARGS)

push-highlights:
	uv run python manage.py push_highlights $(ARGS)

pull:
	uv run python manage.py pull_content $(ARGS)

watch:
	npm run vendor
	$(MAKE) -j3 watch-css watch-js watch-journal

watch-css:
	npm run css:dev

watch-js:
	npm run js:dev

watch-journal:
	npm run journal:dev

STRIPE_EVENTS = checkout.session.completed,checkout.session.async_payment_succeeded,checkout.session.async_payment_failed,checkout.session.expired,charge.refunded,charge.dispute.created,charge.dispute.closed,refund.failed,payment_intent.succeeded,payment_intent.processing,payment_intent.canceled,payment_intent.payment_failed

stripe-listen:
	docker run --rm --network host stripe/stripe-cli:latest listen \
		--api-key "$$(grep '^STRIPE_SECRET_KEY=' .env | cut -d= -f2-)" \
		--events $(STRIPE_EVENTS) \
		--forward-to localhost:8000/payments/webhook/
