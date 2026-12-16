---
title: Guardian
emoji: 🛡️
colorFrom: blue
colorTo: indigo
sdk: docker
app_port: 7860
pinned: true
short_description: Crowd-aware order guard for Delta Exchange (hackathon prototype)
---

# Guardian

Checks every copy-trade order against the herd before it reaches Delta Exchange's order book, and places,
resizes, hedges or blocks it. Live data from Delta India's public API; orders to Delta's testnet with the team's
own API key (set `DELTA_TESTNET_KEY` and `DELTA_TESTNET_SECRET` as Space secrets).

Source code and README: see the team's GitHub repository.
