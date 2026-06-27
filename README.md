# EVEZ Cloud Gateway

Unified API gateway running on Railway. Routes requests to Arena, Commerce, Nexus, and Provider backends.

## Endpoints

| Method | Path | Description |
|--------|------|-------------|
| GET | `/health` | Gateway health check |
| GET | `/arena` | Arena backend health |
| GET | `/arena/match` | Proxy to Arena match service |
| GET | `/arena/matches` | List recent arena matches |
| GET | `/commerce` | Commerce backend health |
| GET | `/commerce/products` | List active products |
| GET | `/nexus` | Nexus backend health |
| GET | `/nexus/events` | List recent nexus events |
| GET | `/v1/models` | Proxy to Provider models |
| POST | `/v1/chat/completions` | Proxy to Provider chat |
| POST | `/api-keys` | Create API key (auth required if `EVEZ_API_AUTH_SECRET` set) |

## Security Features

- **CORS**: Configurable via `CORS_ORIGINS` env var (comma-separated origins)
- **Rate limiting**: Per-IP, configurable via `RATE_LIMIT_MAX` and `RATE_LIMIT_AUTH_MAX`
- **Auth**: Optional API key auth for sensitive endpoints via `EVEZ_API_AUTH_SECRET`
- **Proxy timeouts**: Configurable via `PROXY_TIMEOUT`, returns 504 on timeout
- **Input validation**: JSON parsing and length checks on all POST endpoints
- **Request logging**: All requests logged with method, path, status, and duration

## Environment Variables

| Variable | Default | Description |
|----------|---------|-------------|
| `PORT` | `8080` | Server port |
| `VULTR_ARENA_URL` | `http://66.42.125.106:9800` | Arena backend |
| `VULTR_COMMERCE_URL` | `http://66.42.125.106:9700` | Commerce backend |
| `VULTR_NEXUS_URL` | `http://66.42.125.106:10014` | Nexus backend |
| `VULTR_PROVIDER_URL` | `http://66.42.125.106:9100` | Provider backend |
| `CORS_ORIGINS` | `http://localhost:3000,http://localhost:8080` | Allowed CORS origins |
| `RATE_LIMIT_WINDOW` | `60` | Rate limit window (seconds) |
| `RATE_LIMIT_MAX` | `60` | Max requests per window |
| `RATE_LIMIT_AUTH_MAX` | `20` | Max requests per window for auth endpoints |
| `PROXY_TIMEOUT` | `5` | Backend proxy timeout (seconds) |
| `EVEZ_API_AUTH_SECRET` | *(empty)* | Secret for API key auth (empty = no auth) |
| `EVEZ_DB_PATH` | `./evez-gateway.db` | SQLite database path |

## Also Includes

- **Health Monitor** (`health-monitor.py`) — Watches all EVEZ surfaces from an independent Railway deployment

## Why

If Vultr dies, this still runs. Two surfaces watching each other = no single point of failure.
