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

health:
    podman compose exec -T kutimo sh -c 'python -m kutimo.rpc.healthcheck "127.0.0.1:$GRPC_PORT"'

proto:
    uv run --locked python -m grpc_tools.protoc -I src -I "$(uv run --locked python -c 'from pathlib import Path; from google.api import resource_pb2; print(Path(resource_pb2.__file__).parents[2])')" --python_out=src --grpc_python_out=src --mypy_out=src --mypy_grpc_out=src src/kutimo/rpc/v1/activity.proto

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
