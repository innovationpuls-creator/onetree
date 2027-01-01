#!/usr/bin/env bash
# Production templates and smoke, with isolated TLS and no public connections.
set -euo pipefail
root="$(cd "$(dirname "$0")/../.." && pwd)"
dir="$(mktemp -d)"
network="onetree-tls-$$"
image=nginx:1.28-alpine
cleanup() {
  docker rm -f "$network-edge" "$network-upstream" "$network-dom" >/dev/null 2>&1 || true
  docker network rm "$network" >/dev/null 2>&1 || true
  rm -rf "$dir"
}
trap cleanup EXIT
export PUBLIC_IPV4=192.0.2.10 BASE_URL=https://nginx
export SMOKE_ACCOUNT=fixture@example.test SMOKE_PASSWORD=test-only
export MAINTENANCE_BYPASS_TOKEN=smoke-test-only
export CURL_CA_BUNDLE="$dir/cert.pem" NO_PROXY='*' no_proxy='*'
cat > "$dir/cert.conf" <<'CONF'
[req]
distinguished_name=dn
x509_extensions=ext
prompt=no
[dn]
CN=onetree.chat
[ext]
subjectAltName=DNS:onetree.chat,IP:192.0.2.10
basicConstraints=critical,CA:TRUE
CONF
openssl req -x509 -nodes -newkey rsa:2048 -days 1 -config "$dir/cert.conf" \
  -keyout "$dir/key.pem" -out "$dir/cert.pem" 2>/dev/null
for name in onetree-domain onetree-ip; do
  mkdir -p "$dir/live/$name"
  cp "$dir/key.pem" "$dir/live/$name/privkey.pem"
  cp "$dir/cert.pem" "$dir/live/$name/fullchain.pem"
done
cat > "$dir/upstream.conf" <<'NGINX'
server {
    listen 8000;
    location = /api/auth/login { return 200 '{"access_token":"test"}'; }
    location = /api/auth/me {
        if ($http_authorization != "Bearer test") { return 401; }
        return 200 '{"identifier":"fixture@example.test"}';
    }
    location /api/health/ { return 200 '{"status":"ok","database":"connected","knowledge_base_worker":"connected"}'; }
    location / { return 404; }
}
server {
    listen 8100;
    location /api/ai/health/ { return 200 '{"status":"ok","backend":"connected"}'; }
    location / { default_type text/event-stream; return 200 'event: start\ndata: {}\n\nevent: done\ndata: {}\n\n'; }
}
NGINX
cat > "$dir/dom.conf" <<'NGINX'
server {
    listen 8080;
    if ($http_authorization != "") { return 403; }
    if ($http_proxy_authorization != "") { return 403; }
    if ($http_cookie != "") { return 403; }
    if ($http_x_onetree_maintenance_bypass != "") { return 403; }
    location = / { return 200 'dom'; }
    location / { return 404; }
}
NGINX
docker network create "$network" >/dev/null
docker run -d --name "$network-upstream" --network "$network" --network-alias backend \
  --network-alias ai-gateway \
  -v "$dir/upstream.conf:/etc/nginx/conf.d/default.conf:ro" "$image" >/dev/null
# Map the two container ports to ephemeral loopback ports, preserving Host,
# SNI, verification, paths, body and headers of every real curl invocation.
export REAL_CURL
REAL_CURL="$(command -v curl)"
cat > "$dir/curl" <<'PY'
#!/usr/bin/env python3
import os,sys
args=sys.argv[1:]
if "--connect-to" in args:
    i=args.index("--connect-to")+1
    host,port,upstream,target=args[i].split(":")
    assert upstream=="nginx" and target==port
    if host == os.environ["PUBLIC_IPV4"] and os.environ["NGINX_CONFIG_MODE"] == "production":
        assert args[-1] == f"https://{host}/" and "--head" in args
        assert not any(a in args for a in ("--header", "-H", "--user", "-u", "--data", "--data-binary", "--cookie", "-b"))
        with open(os.environ["DOM_PROBE_LOG"], "a", encoding="utf-8") as log:
            log.write("dom\n")
    args[i]=f"{host}:{port}:127.0.0.1:"+os.environ["PORT_"+port]
else:
    assert args[-1]=="https://onetree.chat/" and "--header" not in args
    args.extend(["--connect-to","onetree.chat:443:127.0.0.1:"+os.environ["PORT_443"]])
os.execv(os.environ["REAL_CURL"],["curl",*args])
PY
chmod +x "$dir/curl"
export PORT_80 PORT_443 NGINX_CONFIG_MODE DOM_PROBE_LOG="$dir/dom-probes.log"
start_edge() {
  docker run -d --name "$network-edge" --network "$network" \
    -p 127.0.0.1::443 -p 127.0.0.1::80 \
    -v "$dir/live:/etc/letsencrypt/live:ro" \
    -v "$root/deploy/nginx/nginx.conf:/etc/nginx/nginx.conf:ro" \
    -v "$root/deploy/nginx/conf.d/$NGINX_CONFIG_MODE.conf.template:/etc/nginx/templates/default.conf.template:ro" \
    -e PUBLIC_IPV4 -e MAINTENANCE_BYPASS_TOKEN "$image" >/dev/null
  PORT_80="$(docker port "$network-edge" 80/tcp | cut -d: -f2)"
  PORT_443="$(docker port "$network-edge" 443/tcp | cut -d: -f2)"
  host="$PUBLIC_IPV4"
  [[ "$NGINX_CONFIG_MODE" == production-ip ]] || host=onetree.chat
  curl -fsS --retry 8 --retry-connrefused --retry-delay 1 \
    --connect-to "$host:443:127.0.0.1:$PORT_443" "https://$host/" >/dev/null
}

for mode in production-ip production; do
  NGINX_CONFIG_MODE="$mode"
  : > "$DOM_PROBE_LOG"
  start_edge
  if [[ "$mode" == production ]]; then
    # Domain-only installs have no DOM container or DNS alias at all.
    env -u ONETREE_DOM_REQUIRED PATH="$dir:$PATH" "$root/deploy/bin/smoke"
    [[ ! -s "$DOM_PROBE_LOG" ]]
    docker rm -f "$network-edge" >/dev/null

    # The alias resolves, but no service listens on the DOM port.
    docker run -d --name "$network-dom" --network "$network" --network-alias dom-web "$image" >/dev/null
    start_edge
    if output="$(ONETREE_DOM_REQUIRED=1 PATH="$dir:$PATH" "$root/deploy/bin/smoke" 2>&1)"; then
      echo 'required DOM unexpectedly passed while unreachable' >&2
      exit 1
    fi
    [[ "$output" == *'smoke check failed: DOM HTTPS'* ]]
    [[ "$(wc -l < "$DOM_PROBE_LOG" | tr -d ' ')" == 1 ]]
    docker rm -f "$network-edge" "$network-dom" >/dev/null

    docker run -d --name "$network-dom" --network "$network" --network-alias dom-web \
      -v "$dir/dom.conf:/etc/nginx/conf.d/default.conf:ro" "$image" >/dev/null
    : > "$DOM_PROBE_LOG"
    start_edge
    curl -fsS --head --retry 8 --retry-connrefused --retry-delay 1 \
      --connect-to "$PUBLIC_IPV4:443:127.0.0.1:$PORT_443" "https://$PUBLIC_IPV4/" >/dev/null
    dom_before="$(docker logs "$network-dom" 2>&1 | grep -c '"HEAD / HTTP/1.1" 200' || true)"
  fi
  ONETREE_DOM_REQUIRED=1 PATH="$dir:$PATH" "$root/deploy/bin/smoke"
  if [[ "$mode" == production ]]; then
    [[ "$(wc -l < "$DOM_PROBE_LOG" | tr -d ' ')" == 1 ]]
    # The DOM fixture rejects credentials and maintenance bypass headers, so
    # successful smoke proves that its actual probe arrived without either.
    dom_after="$(docker logs "$network-dom" 2>&1 | grep -c '"HEAD / HTTP/1.1" 200' || true)"
    [[ "$dom_after" -eq $((dom_before + 1)) ]]
    # Check the fixture itself would reject accidental forwarding, using only
    # dummy values and a separate request from the smoke probe.
    for header in 'Authorization: Bearer dummy' 'Proxy-Authorization: Basic dummy' \
      'Cookie: session=dummy' 'X-OneTree-Maintenance-Bypass: dummy'; do
      code="$(curl -sS --head --output /dev/null --write-out '%{http_code}' \
        --header "$header" --connect-to "$PUBLIC_IPV4:443:127.0.0.1:$PORT_443" \
        "https://$PUBLIC_IPV4/")"
      [[ "$code" == 403 ]]
    done
    [[ "$(curl -fsS --connect-to "$PUBLIC_IPV4:443:127.0.0.1:$PORT_443" "https://$PUBLIC_IPV4/")" == dom ]]
  else
    [[ ! -s "$DOM_PROBE_LOG" ]]
  fi
  for route in ai/stream chat/message forest/ai/stream leaf/courses/c/chapters/1/generate \
    branch/canopy/report/stream admin/knowledge-base/agent/stream; do
    response="$(curl -fsS --connect-to "$host:443:127.0.0.1:$PORT_443" -X POST "https://$host/api/$route")"
    [[ "$response" == $'event: start\ndata: {}\n\nevent: done\ndata: {}' ]]
  done
  docker rm -f "$network-edge" >/dev/null
  if [[ "$mode" == production ]]; then docker rm -f "$network-dom" >/dev/null; fi
done
echo 'production TLS smoke passed'
