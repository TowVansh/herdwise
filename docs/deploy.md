# Deploying Guardian and connecting the testnet key

## 1. The testnet key (real orders, demo money)

1. Log in to Delta Exchange India's **demo (testnet) account**.
2. Create an API key with **trading** permission.
3. Keep the key and the secret somewhere safe. They are never committed to this repository.
4. On the server, set:
   ```
   DELTA_TESTNET_KEY=<key>
   DELTA_TESTNET_SECRET=<secret>
   ```
5. Open the app.
   - The header's **Orders** chip should read "Delta testnet · own API key".
   - If it shows `ip_not_whitelisted_for_api_key`, the message names the server's IP. Add that IP to the key's
     whitelist on Delta and reload.

Without a key, Guardian still decides on live data and simulates the orders on Delta India's live book, labelled on
screen.

## 2. Hugging Face Space (free, public link)

1. Make a **write** token on huggingface.co (Settings → Access Tokens).
2. In a terminal, from the repository root:
   ```
   py -m pip install huggingface_hub
   py deploy/push_to_hf_space.py <hf-username>/guardian
   ```
   - The script asks for the token, or reads `HF_TOKEN`.
   - If `DELTA_TESTNET_KEY` and `DELTA_TESTNET_SECRET` are set in that shell, they become the Space's secrets.
   - `--dry-run` lists the files it would upload, without uploading.
3. A few minutes later the app is at `https://<hf-username>-guardian.hf.space`.
4. Put that link in the README's **Live app** line.

Hugging Face's outbound IP can change. If Delta's key needs a fixed IP whitelist, use Render instead.

## 3. Render (fixed outbound IPs)

`render.yaml` describes the service, built from the `Dockerfile`:
1. Create a Render Blueprint from this repository.
2. Add `DELTA_TESTNET_KEY` and `DELTA_TESTNET_SECRET` as secret environment variables.
3. Whitelist Render's outbound IPs on the Delta key.

## 4. Settings

| Variable | What it does |
|---|---|
| `DELTA_TESTNET_KEY`, `DELTA_TESTNET_SECRET` | the demo account's key; without them, orders are simulated and labelled |
| `GUARDIAN_FEED=rest` | poll Delta's public trades over REST instead of the WebSocket (for networks that block WebSockets) |
| `PORT` | the port inside the container (the Dockerfile defaults to 7860) |

## 5. Before the demo

- Press **Close all positions**, so the testnet account starts flat.
- Check the header chips: live data green, orders on the testnet.
- See `docs/guardian-demo.md` for the 7-minute script.
