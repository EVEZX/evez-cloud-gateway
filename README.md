# FREEE Health Monitor

Runs on Railway. Watches all EVEZ surfaces. Second pair of eyes outside the lava.

## Endpoints
- `GET /health` — Am I alive?
- `GET /check` — Check all surfaces (Vultr, Railway, GitHub Pages)

## Why
If Vultr dies, this still runs. If Railway provider dies, Vultr still runs.
Two surfaces watching each other = no single point of failure.
