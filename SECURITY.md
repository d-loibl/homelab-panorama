# Security policy

Homelab Panorama is a hobby project for trusted home networks. It has no built-in
authentication and is not meant to be exposed to the internet.

## Reporting a vulnerability

Please use GitHub's private vulnerability reporting
(**Security → Report a vulnerability**) instead of opening a public issue.
I will answer on a best-effort basis.

## Hardening tips

- Keep Panorama on your LAN/VPN or behind a reverse proxy with authentication.
- Do not set `PANORAMA_ALLOWED_HOSTS=*`. List the names you actually use instead;
  the host/origin check is what keeps other web pages in your LAN from reading
  the scene via DNS rebinding or a cross-site WebSocket.
- Use the container socket-proxy setup from `docker-compose.live.yml` instead of
  mounting `/var/run/docker.sock` into the Panorama container. It only allows
  `GET` on `/_ping`, `/version`, `/containers/json` and
  `/containers/<id>/stats`; verify it with
  `docker exec -i homelab-panorama python - < scripts/check_socket_proxy.py`
  (see README, "Verify the container socket proxy"). Do not widen the allowlist:
  `/containers/<id>/json` exposes every container's environment, including
  secrets.
- Give the host API key read-only scopes.
