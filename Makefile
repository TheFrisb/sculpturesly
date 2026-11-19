up:
	docker compose up -d

down:
	docker compose down

clean-volumes:
	docker compose down -v

format:
	uv run ruff format .
	-uv run djlint --reformat --quiet .
	npx prettier --write "**/*.js"

check-format:
	uv run ruff format --check .
	uv run djlint --check --quiet .
	npx prettier --check "**/*.js"

setup-dev: up
	uv sync
	test -f .env || { cp .env.example .env && sed -i "s|^DJANGO_SECRET_KEY=$$|DJANGO_SECRET_KEY=$$(uv run python -c 'import secrets; print(secrets.token_urlsafe(50))')|" .env; }
	until docker compose exec -T db pg_isready -h 127.0.0.1 -q; do sleep 1; done
	uv run python manage.py migrate

build:
	npm run build

watch:
	npm run vendor
	$(MAKE) -j2 watch-css watch-js

watch-css:
	npm run css:dev

watch-js:
	npm run js:dev
