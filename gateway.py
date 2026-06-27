#!/usr/bin/env python3
"""
EVEZ Cloud Gateway — Unified API on Railway
Combines Arena + Commerce + Nexus + Provider into a single Railway service.

Security features:
  - Configurable CORS with origin validation
  - Per-IP rate limiting (stricter on auth endpoints)
  - Optional Bearer token auth for sensitive endpoints
  - Constant-time token comparison (timing-attack safe)
  - Proper error handling with structured JSON errors
  - Request logging with duration tracking
  - DB connections scoped per-request with WAL mode
"""
import aiohttp
import asyncio
import hashlib
import json
import logging
import os
import secrets
import sqlite3
import time
from aiohttp import web
from collections import defaultdict

# --- Logging ---
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger("evez-gateway")

# --- Configuration (all env-driven, no hardcoded secrets) ---
DB_PATH = os.getenv(
    "EVEZ_DB_PATH",
    os.path.join(os.path.dirname(os.path.abspath(__file__)), "evez-gateway.db"),
)

VULTR_ARENA = os.getenv("VULTR_ARENA_URL", "http://66.42.125.106:9800")
VULTR_COMMERCE = os.getenv("VULTR_COMMERCE_URL", "http://66.42.125.106:9700")
VULTR_NEXUS = os.getenv("VULTR_NEXUS_URL", "http://66.42.125.106:10014")
VULTR_PROVIDER = os.getenv("VULTR_PROVIDER_URL", "http://66.42.125.106:9100")

# CORS — default restrictive; override via env for production
CORS_ORIGINS = [o.strip() for o in os.getenv("CORS_ORIGINS", "").split(",") if o.strip()]

# Rate limiting
RATE_LIMIT_WINDOW = int(os.getenv("RATE_LIMIT_WINDOW", "60"))
RATE_LIMIT_MAX = int(os.getenv("RATE_LIMIT_MAX", "60"))
RATE_LIMIT_AUTH_MAX = int(os.getenv("RATE_LIMIT_AUTH_MAX", "20"))

# Proxy
PROXY_TIMEOUT = int(os.getenv("PROXY_TIMEOUT", "5"))

# Auth — empty = auth disabled (open); set a strong secret to enable
API_AUTH_SECRET = os.getenv("EVEZ_API_AUTH_SECRET", "")

START_TIME = time.time()


# --- Database ---
def get_db():
    """Return a new SQLite connection scoped to the caller. Always close when done."""
    db = sqlite3.connect(DB_PATH)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA journal_mode=WAL")
    db.execute("PRAGMA foreign_keys=ON")
    return db


def init_db():
    db = sqlite3.connect(DB_PATH)
    db.execute("""CREATE TABLE IF NOT EXISTS arena_matches (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        player1 TEXT, player2 TEXT, winner TEXT,
        consciousness_score REAL, created_at REAL
    )""")
    db.execute("""CREATE TABLE IF NOT EXISTS products (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        name TEXT, price REAL, description TEXT, category TEXT,
        stripe_link TEXT, active INTEGER DEFAULT 1
    )""")
    db.execute("""CREATE TABLE IF NOT EXISTS api_keys (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        key_hash TEXT UNIQUE, name TEXT, email TEXT,
        created_at REAL, rate_limit INTEGER DEFAULT 60,
        active INTEGER DEFAULT 1
    )""")
    db.execute("""CREATE TABLE IF NOT EXISTS nexus_events (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        source TEXT, event_type TEXT, payload TEXT,
        created_at REAL
    )""")
    db.commit()
    db.close()


init_db()


# --- Rate Limiter (in-memory, per-IP) ---
class RateLimiter:
    def __init__(self):
        self._buckets = defaultdict(list)

    def is_allowed(self, key: str, max_requests: int, window: int) -> bool:
        now = time.time()
        self._buckets[key] = [t for t in self._buckets[key] if now - t < window]
        if len(self._buckets[key]) >= max_requests:
            return False
        self._buckets[key].append(now)
        return True


rate_limiter = RateLimiter()


# --- Middleware ---
@web.middleware
async def request_logging_middleware(request, handler):
    """Log every request with method, path, status, and duration."""
    start = time.time()
    try:
        resp = await handler(request)
        dur = time.time() - start
        logger.info(f"{request.method} {request.path} -> {resp.status} ({dur:.3f}s)")
        return resp
    except web.HTTPException:
        raise
    except Exception as e:
        dur = time.time() - start
        logger.error(f"{request.method} {request.path} -> 500 ({dur:.3f}s) {e}")
        return web.json_response({"error": "Internal server error"}, status=500)


@web.middleware
async def cors_middleware(request, handler):
    """CORS with origin validation and preflight handling."""
    if request.method == "OPTIONS":
        resp = web.Response(status=204)
    else:
        resp = await handler(request)

    origin = request.headers.get("Origin", "")
    if CORS_ORIGINS and origin in CORS_ORIGINS:
        allow = origin
    elif CORS_ORIGINS and "*" in CORS_ORIGINS:
        allow = "*"
    else:
        allow = ""

    resp.headers["Access-Control-Allow-Origin"] = allow
    resp.headers["Access-Control-Allow-Methods"] = "GET, POST, OPTIONS"
    resp.headers["Access-Control-Allow-Headers"] = "Authorization, Content-Type, X-API-Key"
    resp.headers["Access-Control-Max-Age"] = "3600"
    return resp


@web.middleware
async def rate_limit_middleware(request, handler):
    """Per-IP rate limiting with stricter limits on auth endpoints."""
    ip = (
        request.headers.get("X-Forwarded-For", request.remote or "unknown")
        .split(",")[0]
        .strip()
    )
    max_req = RATE_LIMIT_AUTH_MAX if request.path.startswith("/api-keys") else RATE_LIMIT_MAX

    if not rate_limiter.is_allowed(ip, max_req, RATE_LIMIT_WINDOW):
        logger.warning(f"Rate limit exceeded: IP={ip} path={request.path}")
        return web.json_response(
            {"error": "Rate limit exceeded", "retry_after": RATE_LIMIT_WINDOW},
            status=429,
        )

    return await handler(request)


def verify_api_key(request):
    """Verify Bearer token or X-API-Key header. Uses constant-time comparison."""
    if not API_AUTH_SECRET:
        return True  # Auth not configured

    auth_header = request.headers.get("Authorization", "")
    api_key = request.headers.get("X-API-Key", "")

    if auth_header.startswith("Bearer "):
        token = auth_header[7:]
    elif api_key:
        token = api_key
    else:
        return False

    return secrets.compare_digest(token, API_AUTH_SECRET)


# --- Proxy ---
async def proxy_request(base_url, path, request, method="GET"):
    """Proxy a request to a backend with timeout, error handling, and header forwarding."""
    if not base_url:
        return web.json_response(
            {"error": "Backend not configured", "path": path}, status=503
        )

    target = f"{base_url}{path}"
    try:
        async with aiohttp.ClientSession() as session:
            headers = {}
            for hdr in ("Authorization", "Content-Type", "X-API-Key"):
                if hdr in request.headers:
                    headers[hdr] = request.headers[hdr]

            kwargs = {
                "timeout": aiohttp.ClientTimeout(total=PROXY_TIMEOUT),
                "headers": headers,
            }

            if method == "POST":
                try:
                    kwargs["data"] = await request.read()
                except Exception:
                    pass

            async with session.request(method, target, **kwargs) as resp:
                body = await resp.text()
                return web.Response(
                    text=body,
                    status=resp.status,
                    content_type=resp.headers.get("Content-Type", "application/json"),
                )
    except aiohttp.ClientTimeout:
        logger.error(f"Proxy timeout: {target}")
        return web.json_response(
            {"error": "Backend timeout", "backend": base_url}, status=504
        )
    except aiohttp.ClientError as e:
        logger.error(f"Proxy error: {target} -> {e}")
        return web.json_response(
            {"error": "Backend unavailable", "backend": base_url}, status=502
        )
    except Exception as e:
        logger.error(f"Proxy unexpected error: {target} -> {e}")
        return web.json_response(
            {"error": "Internal proxy error"}, status=502
        )


# --- Health ---
async def handle_health(request):
    uptime = time.time() - START_TIME
    return web.json_response({
        "status": "healthy",
        "service": "evez-cloud-gateway",
        "uptime_seconds": round(uptime, 1),
        "backends": {
            "arena": VULTR_ARENA,
            "commerce": VULTR_COMMERCE,
            "nexus": VULTR_NEXUS,
            "provider": VULTR_PROVIDER,
        },
        "version": "1.2.0-railway",
    })


# --- Arena Routes ---
async def handle_arena(request):
    return await proxy_request(VULTR_ARENA, "/health", request)


async def handle_arena_match(request):
    return await proxy_request(VULTR_ARENA, "/match", request)


async def handle_arena_matches(request):
    db = get_db()
    try:
        matches = db.execute(
            "SELECT * FROM arena_matches ORDER BY created_at DESC LIMIT 20"
        ).fetchall()
        return web.json_response([dict(m) for m in matches])
    finally:
        db.close()


# --- Commerce Routes ---
async def handle_commerce(request):
    return await proxy_request(VULTR_COMMERCE, "/health", request)


async def handle_products(request):
    db = get_db()
    try:
        products = db.execute(
            "SELECT * FROM products WHERE active=1"
        ).fetchall()
        return web.json_response([dict(p) for p in products])
    finally:
        db.close()


# --- Nexus Routes ---
async def handle_nexus(request):
    return await proxy_request(VULTR_NEXUS, "/health", request)


async def handle_nexus_events(request):
    db = get_db()
    try:
        events = db.execute(
            "SELECT * FROM nexus_events ORDER BY created_at DESC LIMIT 50"
        ).fetchall()
        return web.json_response([dict(e) for e in events])
    finally:
        db.close()


# --- API Key Management ---
async def handle_create_key(request):
    if API_AUTH_SECRET and not verify_api_key(request):
        return web.json_response({"error": "Unauthorized"}, status=401)

    try:
        data = await request.json()
    except (json.JSONDecodeError, Exception):
        return web.json_response({"error": "Invalid JSON"}, status=400)

    name = data.get("name", "anonymous")
    email = data.get("email", "")

    if len(name) > 100 or len(email) > 255:
        return web.json_response({"error": "Input too long"}, status=400)

    key = secrets.token_hex(24)
    key_hash = hashlib.sha256(key.encode()).hexdigest()

    db = get_db()
    try:
        db.execute(
            "INSERT INTO api_keys (key_hash, name, email, created_at) VALUES (?, ?, ?, ?)",
            (key_hash, name, email, time.time()),
        )
        db.commit()
        logger.info(f"API key created: name={name}")
        return web.json_response({"api_key": f"evez-{key}", "created": True}, status=201)
    except sqlite3.IntegrityError:
        return web.json_response({"error": "Key already exists"}, status=409)
    finally:
        db.close()


# --- Provider Proxy ---
async def handle_provider_models(request):
    return await proxy_request(VULTR_PROVIDER, "/v1/models", request)


async def handle_provider_chat(request):
    return await proxy_request(
        VULTR_PROVIDER, "/v1/chat/completions", request, method="POST"
    )


# --- App ---
app = web.Application(
    middlewares=[request_logging_middleware, cors_middleware, rate_limit_middleware]
)
app.router.add_get("/health", handle_health)
app.router.add_get("/arena", handle_arena)
app.router.add_get("/arena/match", handle_arena_match)
app.router.add_get("/arena/matches", handle_arena_matches)
app.router.add_get("/commerce", handle_commerce)
app.router.add_get("/commerce/products", handle_products)
app.router.add_get("/nexus", handle_nexus)
app.router.add_get("/nexus/events", handle_nexus_events)
app.router.add_get("/v1/models", handle_provider_models)
app.router.add_post("/v1/chat/completions", handle_provider_chat)
app.router.add_post("/api-keys", handle_create_key)

if __name__ == "__main__":
    port = int(os.getenv("PORT", 8080))
    logger.info(f"EVEZ Cloud Gateway v1.2.0 starting on :{port}")
    logger.info(f"Auth: {'enabled' if API_AUTH_SECRET else 'disabled'}")
    logger.info(f"CORS origins: {CORS_ORIGINS or '(none — CORS headers will be empty)'}")
    web.run_app(app, host="0.0.0.0", port=port)
