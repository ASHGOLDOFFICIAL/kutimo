# Kutimo

Kutimo is the habit and activity tracking service. It uses gRPC and PostgreSQL.

## Run locally

Enter the development shell, then create a local environment file on first checkout.

```sh
nix develop
test -f .env || install -m 600 .env.example .env
just build
just up
just migrate
just health
```

Edit `.env` to change the local bind address, port, or PostgreSQL credentials.
Run `just down` to stop the stack.

## Development checks

The database tests start PostgreSQL with Testcontainers. Have Docker or the
rootless Podman API socket running before invoking the checks.

```sh
uv sync --locked
just check
```

## Demo catalogue

Create starter learning, nutrition, and sports categories plus activity and
habit templates with an administrator token:

```sh
nix develop --command uv run --locked python tools/seed_demo_catalogue.py
```

The script prompts for the token and uses the configured Rajtigo permissions.
