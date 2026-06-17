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
from aiohttp import web

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("evez-gateway")

# --- Database ---
DB_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "evez-gateway.db")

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

# --- Vultr backend URLs (fallback) ---
VULTR_ARENA = os.getenv("VULTR_ARENA_URL", "http://66.42.125.106:9800")
VULTR_COMMERCE = os.getenv("VULTR_COMMERCE_URL", "http://66.42.125.106:9700")
VULTR_NEXUS = os.getenv("VULTR_NEXUS_URL", "http://66.42.125.106:10014")
VULTR_PROVIDER = os.getenv("VULTR_PROVIDER_URL", "http://66.42.125.106:9100")

START_TIME = time.time()

async def proxy_request(url, path, request):
    """Proxy a request to a Vultr backend, return response."""
    try:
        target = f"{url}{path}"
        async with aiohttp.ClientSession() as session:
            async with session.get(target, timeout=aiohttp.ClientTimeout(total=5)) as resp:
                body = await resp.text()
                return web.Response(text=body, status=resp.status,
                                    content_type='application/json')
    except Exception as e:
        return web.json_response({"error": str(e), "fallback": True}, status=502)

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
        "version": "1.0.0-railway"
    })

# --- Arena Routes ---
async def handle_arena(request):
    return await proxy_request(VULTR_ARENA, "/health", request)

async def handle_arena_match(request):
    db = sqlite3.connect(DB_PATH)
    db.row_factory = sqlite3.Row
    matches = db.execute("SELECT * FROM arena_matches ORDER BY created_at DESC LIMIT 20").fetchall()
    db.close()
    return web.json_response([dict(m) for m in matches])

# --- Commerce Routes ---
async def handle_commerce(request):
    return await proxy_request(VULTR_COMMERCE, "/health", request)

async def handle_products(request):
    db = sqlite3.connect(DB_PATH)
    db.row_factory = sqlite3.Row
    products = db.execute("SELECT * FROM products WHERE active=1").fetchall()
    db.close()
    return web.json_response([dict(p) for p in products])

# --- Nexus Routes ---
async def handle_nexus(request):
    return await proxy_request(VULTR_NEXUS, "/health", request)

async def handle_nexus_events(request):
    db = sqlite3.connect(DB_PATH)
    db.row_factory = sqlite3.Row
    events = db.execute("SELECT * FROM nexus_events ORDER BY created_at DESC LIMIT 50").fetchall()
    db.close()
    return web.json_response([dict(e) for e in events])

# --- API Key Management ---
async def handle_create_key(request):
    data = await request.json()
    import hashlib, secrets
    key = secrets.token_hex(24)
    key_hash = hashlib.sha256(key.encode()).hexdigest()
    db = sqlite3.connect(DB_PATH)
    db.execute("INSERT INTO api_keys (key_hash, name, email, created_at) VALUES (?, ?, ?, ?)",
               (key_hash, data.get("name", "anonymous"), data.get("email", ""), time.time()))
    db.commit()
    db.close()
    return web.json_response({"api_key": f"evez-{key}", "created": True})

# --- Provider Proxy ---
async def handle_provider_models(request):
    return await proxy_request(VULTR_PROVIDER, "/v1/models", request)

async def handle_provider_chat(request):
    return await proxy_request(VULTR_PROVIDER, "/v1/chat/completions", request)

# --- App ---
app = web.Application()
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
    logger.info(f"EVEZ Cloud Gateway starting on port {port}")
    web.run_app(app, host="0.0.0.0", port=port)
