up:
	docker compose up -d

down:
	docker compose down

clean-volumes:
	docker compose down -v

format:
	uv run ruff format .

setup-dev: up
	uv sync
	test -f .env || { cp .env.example .env && sed -i "s|^DJANGO_SECRET_KEY=$$|DJANGO_SECRET_KEY=$$(uv run python -c 'import secrets; print(secrets.token_urlsafe(50))')|" .env; }
	until docker compose exec -T db pg_isready -h 127.0.0.1 -q; do sleep 1; done
	uv run python manage.py migrate
	uv run python manage.py shell -v 0 -c "from django.contrib.auth import get_user_model; User = get_user_model(); User.objects.filter(username='admin').exists() or User.objects.create_superuser('admin', 'admin@example.com', 'admin')"
