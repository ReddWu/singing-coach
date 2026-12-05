#!/bin/bash
# Share this computer's recognition server with the hosted page (https://reddwu.github.io/singing-coach/)
# through a free Cloudflare quick tunnel. Only the recognition API is reachable, never files.
# The page reads the tunnel address from backend.json, so this script commits and pushes that file.
cd "$(dirname "$0")/.." || exit 1
PORT=5174
if ! command -v cloudflared >/dev/null; then echo "[1/5] Installing cloudflared…"; brew install cloudflared || { echo "Could not install cloudflared"; exit 1; }; fi
echo "[2/5] Starting the recognition server on port $PORT…"
pkill -f "server.py $PORT" 2>/dev/null
pkill -f "cloudflared tunnel --url http://localhost:$PORT" 2>/dev/null
sleep 1
VOICELINE_PUBLIC=1 VOICELINE_HOST=127.0.0.1 nohup python3 server.py $PORT > /tmp/voiceline-public.log 2>&1 &
SERVER=$!
nohup caffeinate -dims -w $SERVER > /dev/null 2>&1 &   # keep the computer awake while the server runs
sleep 2
if ! curl -sf -m 5 "http://127.0.0.1:$PORT/api/health" > /dev/null; then echo "The server did not start. Log:"; tail -20 /tmp/voiceline-public.log; exit 1; fi
echo "[3/5] Opening the tunnel…"
: > /tmp/voiceline-tunnel.log
nohup cloudflared tunnel --url http://localhost:$PORT --no-autoupdate > /tmp/voiceline-tunnel.log 2>&1 &
URL=""
for i in $(seq 1 40); do
  URL=$(grep -o 'https://[a-z0-9-]*\.trycloudflare\.com' /tmp/voiceline-tunnel.log | head -1)
  [ -n "$URL" ] && break
  sleep 1
done
if [ -z "$URL" ]; then echo "No tunnel address. Log:"; tail -20 /tmp/voiceline-tunnel.log; exit 1; fi
echo "      $URL"
echo "[4/5] Telling the live page where the server is (git push)…"
git pull -q --rebase --autostash origin main
echo "{\"api\":\"$URL/\"}" > backend.json
git add backend.json
git commit -q -m "Point the hosted page at the current recognition server"
git push -q origin main || { echo "git push failed. Send this address instead: $URL"; }
echo "[5/5] Done."
echo "Recognition server is public at $URL (the live page picks it up in about a minute)"
