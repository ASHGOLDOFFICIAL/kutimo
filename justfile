default:
    @just --list

build:
    podman compose build

up:
    podman compose up -d

down:
    podman compose down

restart:
    podman compose restart

rebuild:
    podman compose up --build -d

logs:
    podman compose logs -f

ps:
    podman compose ps

db-shell:
    podman compose exec postgres sh -c 'psql -U "$POSTGRES_USER" -d "$POSTGRES_DB"'

migrate:
    podman compose run --rm -T kutimo alembic upgrade head

lint:
    ruff check .

format:
    ruff format .

typecheck:
    pyright

test:
    uv run --locked pytest

checkstyle:
    ruff check .
    ruff format --check .
    pyright

check: checkstyle test
