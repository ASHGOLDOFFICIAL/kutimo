# Kutimo

Kutimo is the simple habit tracking service.

## Set up

```sh
nix develop
install -m 600 .env.example .env  # First checkout only
uv sync --locked
just check
```

## Configuration

| Variable                                            | Purpose                                                                                                                                        |
|-----------------------------------------------------|------------------------------------------------------------------------------------------------------------------------------------------------|
| `KUTIMO_HOST`, `KUTIMO_PORT`                        | Application listener inside the container. Compose maps these to `UVICORN_HOST` and `UVICORN_PORT`. Use `0.0.0.0` for the local Compose stack. |
| `KUTIMO_HOST_BIND`, `KUTIMO_HOST_PORT`              | Host address and port for the published HTTP endpoint. The example uses loopback.                                                              |
| `POSTGRES_DB`, `POSTGRES_USER`, `POSTGRES_PASSWORD` | Local PostgreSQL bootstrap settings. Compose reuses these values for `DATABASE_NAME`, `DATABASE_USER`, and `DATABASE_PASSWORD`.                |

## Database migrations

Build the image and start the local stack with `just build` and `just up`. Run
`just migrate` to apply Alembic revisions in a one-off container using the
same structured database configuration as the application. Migration execution
is explicit and independent of application startup. The migration directory
currently has no domain revisions. Generate the first revision once its schema
has been agreed.

`DATABASE_HOST`, `DATABASE_PORT`, `DATABASE_NAME`, `DATABASE_USER`, and
`DATABASE_PASSWORD` are required for online migrations. Compose supplies these
from the service name, internal port, and PostgreSQL settings. The application
liveness endpoint continues to work independently of database settings.

## External integration

The Rajtigo permission client implements the request and response in the supplied
OpenAPI contract. Its caller supplies an HTTP client with the deployment's
Rajtigo API base URL ending in `/v1` and the verified Autentigo access token.
Denials return false. Invalid replies and upstream failures raise separate errors
for the eventual API layer to map according to the approved policy. No public
route uses the client yet. Local token verification and the route permission
policy depend on the security decisions in `requirements.md`.
