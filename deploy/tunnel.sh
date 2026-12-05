#!/bin/bash
# Share this computer's recognition server with the hosted page (https://reddwu.github.io/singing-coach/)
# through a free Cloudflare quick tunnel. Only the recognition API is reachable, never files.
# The page reads the tunnel address from backend.json, so this script commits and pushes that file.
set -e
cd "$(dirname "$0")/.."
PORT=5174
command -v cloudflared >/dev/null || brew install cloudflared
pkill -f "server.py $PORT" 2>/dev/null || true
pkill -f "cloudflared tunnel --url http://localhost:$PORT" 2>/dev/null || true
VOICELINE_PUBLIC=1 VOICELINE_HOST=127.0.0.1 nohup python3 server.py $PORT > /tmp/voiceline-public.log 2>&1 &
SERVER=$!
nohup caffeinate -dims -w $SERVER > /dev/null 2>&1 &   # keep the computer awake while the server runs
: > /tmp/voiceline-tunnel.log
nohup cloudflared tunnel --url http://localhost:$PORT --no-autoupdate > /tmp/voiceline-tunnel.log 2>&1 &
URL=""
for i in $(seq 1 40); do
  URL=$(grep -o 'https://[a-z0-9-]*\.trycloudflare\.com' /tmp/voiceline-tunnel.log | head -1)
  [ -n "$URL" ] && break
  sleep 1
done
[ -n "$URL" ] || { echo "No tunnel address. Log:"; tail -20 /tmp/voiceline-tunnel.log; exit 1; }
# the new address can take a little while to resolve from this computer; do not give up if it does not
for i in $(seq 1 10); do curl -sf -m 5 "$URL/api/health" > /dev/null && break; sleep 2; done
curl -s -m 10 "$URL/api/health" || echo "(could not reach $URL from this computer yet; carrying on)"; echo
echo "{\"api\":\"$URL/\"}" > backend.json
git add backend.json
git commit -q -m "Point the hosted page at the current recognition server" || true
git pull -q --rebase --autostash origin main && git push -q origin main
echo "Recognition server is public at $URL (the live page picks it up in about a minute)"
