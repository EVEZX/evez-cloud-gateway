#!/usr/bin/env python3
"""FREEE Health Monitor — Runs on Railway, watches all surfaces."""
from aiohttp import web
import json, urllib.request, time, os

P = os.getenv("VULTR_PROVIDER_URL", "http://66.42.125.106:9100")
R = "https://evez-provider-production.up.railway.app"

async def handle_health(req):
    """Health check — am I alive?"""
    return web.json_response({
        "status": "healthy",
        "agent": "freee-health-monitor",
        "surface": "railway",
        "timestamp": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    })

async def handle_check(req):
    """Check all surfaces."""
    surfaces = {
        "vultr_provider": f"{P}/health",
        "railway_provider": f"{R}/health",
        "github_pages": "https://evezx.github.io/evez-ai/",
    }
    results = {}
    for name, url in surfaces.items():
        try:
            r = urllib.request.urlopen(url, timeout=10)
            data = json.loads(r.read())
            results[name] = {"status": "alive", "models": data.get("models", 0)}
        except:
            results[name] = {"status": "dead"}
    
    alive = sum(1 for v in results.values() if v["status"] == "alive")
    return web.json_response({
        "surfaces": results,
        "healthy": f"{alive}/{len(surfaces)}",
        "agent": "freee-health-monitor"
    })

async def handle_root(req):
    return web.Response(text="FREEE Health Monitor — Running on Railway, watching the ecosystem")

app = web.Application()
app.router.add_get("/", handle_root)
app.router.add_get("/health", handle_health)
app.router.add_get("/check", handle_check)

if __name__ == "__main__":
    port = int(os.getenv("PORT", "8080"))
    print(f"🩹 FREEE Health Monitor on :{port}")
    web.run_app(app, host="0.0.0.0", port=port)
