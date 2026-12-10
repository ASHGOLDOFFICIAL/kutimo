# Kutimo

Kutimo is the habit and activity tracking service. It uses FastAPI and PostgreSQL.

## Run locally

Enter the development shell, then create a local environment file on first checkout.

```sh
nix develop
test -f .env || install -m 600 .env.example .env
just build
just up
just migrate
curl --fail http://127.0.0.1:8000/health
```

Edit `.env` to change the local bind address, port, or PostgreSQL credentials.
The health check above uses the example address and port. Run `just down` to
stop the stack.

## Development checks

The database tests start PostgreSQL with Testcontainers. Have Docker or the
rootless Podman API socket running before invoking the checks.

```sh
uv sync --locked
just check
```
