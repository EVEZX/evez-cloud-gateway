#!/usr/bin/env python3
"""
EVEZ Cloud Gateway — Unified API on Railway
Combines Arena + Commerce + Nexus into a single Railway service.
Eliminates dependency on Vultr for these critical functions.
"""
import aiohttp
import asyncio
import json
import os
import sqlite3
import time
import logging
import hashlib
import secrets
from aiohttp import web
from aiohttp_middlewares import cors_middleware, error_middleware

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("evez-gateway")

# --- Config ---
GATEWAY_TOKEN = os.getenv("GATEWAY_TOKEN", "")
REQUIRE_AUTH = os.getenv("REQUIRE_AUTH", "false").lower() == "true"
CORS_ORIGINS = os.getenv("CORS_ORIGINS", "*").split(",")

# --- Database ---
DB_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "evez-gateway.db")

def get_db():
    db = sqlite3.connect(DB_PATH)
    db.row_factory = sqlite3.Row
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
        key_hash TEXT, name TEXT, email TEXT,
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

# --- Backend URLs (env vars only, no hardcoded IPs) ---
VULTR_ARENA = os.getenv("VULTR_ARENA_URL", "")
VULTR_COMMERCE = os.getenv("VULTR_COMMERCE_URL", "")
VULTR_NEXUS = os.getenv("VULTR_NEXUS_URL", "")
VULTR_PROVIDER = os.getenv("VULTR_PROVIDER_URL", "")

START_TIME = time.time()

# --- Auth middleware ---
@web.middleware
async def auth_middleware(request, handler):
    if not REQUIRE_AUTH:
        return await handler(request)
    
    auth = request.headers.get("Authorization", "")
    if auth.startswith("Bearer "):
        token = auth[7:]
        if GATEWAY_TOKEN and token == GATEWAY_TOKEN:
            return await handler(request)
    
    # Allow health endpoint without auth
    if request.path == "/health":
        return await handler(request)
    
    return web.json_response({"error": "Unauthorized"}, status=401)

# --- CORS middleware ---
@web.middleware
async def cors_middleware(request, handler):
    resp = await handler(request)
    if isinstance(resp, web.StreamResponse):
        resp.headers["Access-Control-Allow-Origin"] = CORS_ORIGINS[0] if len(CORS_ORIGINS) == 1 else "*"
        resp.headers["Access-Control-Allow-Methods"] = "GET, POST, OPTIONS"
        resp.headers["Access-Control-Allow-Headers"] = "Authorization, Content-Type"
    return resp

async def proxy_request(url, path, request):
    """Proxy a request to a backend, return response."""
    if not url:
        return web.json_response({"error": "Backend not configured", "path": path}, status=503)
    try:
        target = f"{url}{path}"
        async with aiohttp.ClientSession() as session:
            async with session.get(target, timeout=aiohttp.ClientTimeout(total=5)) as resp:
                body = await resp.text()
                return web.Response(text=body, status=resp.status,
                                    content_type='application/json')
    except asyncio.TimeoutError:
        return web.json_response({"error": "Backend timeout", "backend": url}, status=504)
    except Exception as e:
        return web.json_response({"error": str(e), "fallback": True}, status=502)

# --- Health ---
async def handle_health(request):
    uptime = time.time() - START_TIME
    backends_status = {}
    for name, url in [("arena", VULTR_ARENA), ("commerce", VULTR_COMMERCE),
                      ("nexus", VULTR_NEXUS), ("provider", VULTR_PROVIDER)]:
        backends_status[name] = "configured" if url else "not_configured"
    
    return web.json_response({
        "status": "healthy",
        "service": "evez-cloud-gateway",
        "uptime_seconds": round(uptime, 1),
        "backends": backends_status,
        "auth_enabled": REQUIRE_AUTH,
        "version": "1.1.0-railway"
    })

# --- Arena Routes ---
async def handle_arena(request):
    return await proxy_request(VULTR_ARENA, "/health", request)

async def handle_arena_match(request):
    db = get_db()
    try:
        matches = db.execute("SELECT * FROM arena_matches ORDER BY created_at DESC LIMIT 20").fetchall()
        return web.json_response([dict(m) for m in matches])
    finally:
        db.close()

# --- Commerce Routes ---
async def handle_commerce(request):
    return await proxy_request(VULTR_COMMERCE, "/health", request)

async def handle_products(request):
    db = get_db()
    try:
        products = db.execute("SELECT * FROM products WHERE active=1").fetchall()
        return web.json_response([dict(p) for p in products])
    finally:
        db.close()

# --- Nexus Routes ---
async def handle_nexus(request):
    return await proxy_request(VULTR_NEXUS, "/health", request)

async def handle_nexus_events(request):
    db = get_db()
    try:
        events = db.execute("SELECT * FROM nexus_events ORDER BY created_at DESC LIMIT 50").fetchall()
        return web.json_response([dict(e) for e in events])
    finally:
        db.close()

# --- API Key Management ---
async def handle_create_key(request):
    try:
        data = await request.json()
    except json.JSONDecodeError:
        return web.json_response({"error": "Invalid JSON"}, status=400)
    
    name = data.get("name", "anonymous")
    email = data.get("email", "")
    
    key = secrets.token_hex(24)
    key_hash = hashlib.sha256(key.encode()).hexdigest()
    
    db = get_db()
    try:
        db.execute("INSERT INTO api_keys (key_hash, name, email, created_at) VALUES (?, ?, ?, ?)",
                   (key_hash, name, email, time.time()))
        db.commit()
    finally:
        db.close()
    
    logger.info(f"API key created for {name}")
    return web.json_response({"api_key": f"evez-{key}", "created": True}, status=201)

# --- Provider Proxy ---
async def handle_provider_models(request):
    return await proxy_request(VULTR_PROVIDER, "/v1/models", request)

async def handle_provider_chat(request):
    return await proxy_request(VULTR_PROVIDER, "/v1/chat/completions", request)

# --- App ---
app = web.Application(middlewares=[cors_middleware, auth_middleware])
app.router.add_get("/health", handle_health)
app.router.add_get("/arena", handle_arena)
app.router.add_get("/arena/matches", handle_arena_match)
app.router.add_get("/commerce", handle_commerce)
app.router.add_get("/commerce/products", handle_products)
app.router.add_get("/nexus", handle_nexus)
app.router.add_get("/nexus/events", handle_nexus_events)
app.router.add_get("/v1/models", handle_provider_models)
app.router.add_post("/v1/chat/completions", handle_provider_chat)
app.router.add_post("/api-keys", handle_create_key)

if __name__ == "__main__":
    port = int(os.getenv("PORT", 8080))
    host = os.getenv("HOST", "0.0.0.0")
    logger.info(f"EVEZ Cloud Gateway v1.1.0 starting on {host}:{port}")
    logger.info(f"Auth: {'enabled' if REQUIRE_AUTH else 'disabled'}")
    web.run_app(app, host=host, port=port)
