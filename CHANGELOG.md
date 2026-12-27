# Changelog

All notable changes to this project are documented here.
The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and the project uses [Semantic Versioning](https://semver.org/).

## [Unreleased]

## [0.5.3] – 2026-12-27

### Added
- One-click setup: `PANORAMA_MODE` defaults to `auto` (live as soon as
  `HOST_API_KEY` is set, demo otherwise, with a visible "API key missing"
  hint instead of a broken live view).
- Host API auto-detection: with `HOST_URL` empty the address is taken from the
  first browser request's `Host` header (the WebUI link contains the server
  IP); ports 5000/5001 (Unraid 7) and 80/443 are probed for the GraphQL
  endpoint (`app/discovery.py`). `--network=host` setups are detected at
  startup via the local address.
- Router auto-detection: with `ROUTER_URL` empty the `.1` of the server's /24
  is probed for the TR-064 descriptor on port 49000; no router found simply
  leaves it off instead of showing an error.

### Changed
- Community Apps template defaults: `PANORAMA_MODE=auto`, `HOST_URL`,
  `ROUTER_URL` empty; `.env.example` and `deploy/stack.yml` no longer point at
  `host.local`/`router.local` (unresolvable inside a bridge container).
- `healthz` reports `configured_mode`, `hint`, `host` and `host_url`.

## [0.5.2] – 2026-12-27

### Changed
- New app icon (`icon.png`, 512×512): bright hub with four connected nodes on
  a panoramic arc, replacing the procedural orbit icon. AI-generated with
  Gemini image generation (NanoGPT `nano-banana-3`); `scripts/make_icon.py`
  removed.

## [0.5.1] – 2026-12-27

Security patch release.

### Security
- Vendored three.js `generateUUID()` now uses `crypto.getRandomValues()` instead
  of `Math.random()` (resolves CodeQL `js/insecure-randomness`, alert #1 on
  `three.core.js`). `THIRD_PARTY.md` documents the local patch.

## [0.5.0] – 2026-12-27

Rename release: Homelab Orbit is now Homelab Panorama.

### Changed (breaking)
- Renamed the project, repository, GHCR package and image to Homelab Panorama
  / `homelab-panorama` (`ghcr.io/d-loibl/homelab-panorama`). Compose/stack
  services and containers are named `homelab-panorama`, the Unraid template is
  `templates/homelab-panorama.xml` with `<Name>Homelab-Panorama</Name>`, and
  the app title, UI brand, README and docs use the new name.
- Environment variables renamed: `ORBIT_MODE` → `PANORAMA_MODE`,
  `ORBIT_HOST` → `PANORAMA_HOST`, `ORBIT_PORT` → `PANORAMA_PORT`,
  `ORBIT_LANGUAGE` → `PANORAMA_LANGUAGE`, `ORBIT_ALLOWED_HOSTS` →
  `PANORAMA_ALLOWED_HOSTS`. Existing `.env` files, compose stacks and
  templates must be updated.
- Settings/config keys renamed: `orbit_mode` → `panorama_mode`,
  `orbit_host` → `panorama_host`, `orbit_port` → `panorama_port`,
  `orbit_language` → `panorama_language`, `orbit_allowed_hosts` →
  `panorama_allowed_hosts`; `OrbitHub` → `PanoramaHub`; browser storage key
  `orbit-lang` → `panorama-lang`.

### Changed
- Trademark cleanup: user-facing labels, configuration names and module/file
  names are now generic; no third-party brand names are used in prose, config
  or templates. Previously the project used vendor-specific names.
- Environment variables renamed: `UNRAID_URL` → `HOST_URL`,
  `UNRAID_API_KEY` → `HOST_API_KEY`, `UNRAID_VERIFY_TLS` → `HOST_VERIFY_TLS`,
  `FRITZBOX_URL` → `ROUTER_URL`, `FRITZBOX_ENABLED` → `ROUTER_ENABLED`,
  `FRITZBOX_USERNAME` → `ROUTER_USERNAME`, `FRITZBOX_PASSWORD` →
  `ROUTER_PASSWORD`, `DOCKER_PROXY_USER` → `SOCKET_PROXY_USER`. Existing
  `.env` files and stack definitions must be updated.
- `config.yaml` keys renamed: `poll.unraid_seconds` → `poll.host_seconds`,
  `poll.docker_seconds` → `poll.containers_seconds`, `poll.fritzbox_seconds`
  → `poll.router_seconds`, `poll.fritzbox_clients_seconds` →
  `poll.router_clients_seconds`, `fritzbox:` → `router:`, and
  `layout.pinned.unraid` → `layout.pinned.host`. The host node id is `host`.
- `/healthz` keys renamed: `docker_stats` → `container_stats`, `fritzbox` →
  `router`.
- Default endpoints are `http://host.local/graphql` and
  `http://router.local:49000`; the compose/stack service and network are
  named `socket-proxy` with `tcp://socket-proxy:2375` as default
  `DOCKER_HOST`.
- Modules and scripts renamed: `app/collectors/host.py`, `router.py`,
  `containerstats.py`, `tests/test_host.py`, `test_router.py`,
  `test_socket_proxy.py`, `scripts/check_host.py`, `docs/community-apps.md`,
  `deploy/stack.yml`. Imports and references were updated.
- Demo data uses generic node names (e.g. `Workstation`, `dashboard`,
  `container-ui`, `logs`) instead of product names.
- README: the trademark section was removed and replaced by a neutral
  sentence; Community Applications templates, profile and docs no longer use
  brand names in field values or text (submission links are unchanged).

## [0.4.2] – 2026-12-27

Public-release cleanup on a fresh repository history.

### Changed
- Public-release prep: all repository, README, workflow, GHCR and Community
  Apps references now use the canonical account `d-loibl`; completed the
  third-party licence list (`THIRD_PARTY.md`).
- Community Apps template cleaned up for the 2026 submission schema: container
  name `Homelab-Orbit`, every `Config` entry has all nine attributes and an
  empty element text (values only in `Default`), legacy `Date`, `Changes` and
  `TemplateURL` tags removed, `MinVer` set to `6.12.0`, and the maintainer
  profile (`ca_profile.xml`) now describes the person instead of the app.
- The header connection status is no longer overwritten by the translation
  pass, so the status shows "Live" once data arrives (screenshots).
- Removed the draft GitHub release `v0.3.0` that had no tag.

## [0.4.1] – 2026-12-22

Security release: fixes from a security review of v0.4.0.

### Security
- The container template no longer mounts the container-engine socket or adds
  group 0, which amounted to root on the host. Per-container CPU/RAM is off
  there by default and needs the socket proxy (see README). **Containers
  already installed from the template keep the old settings:** remove the
  socket path and `--group-add 0` (Extra Parameters) by hand, then turn off
  `DOCKER_STATS_ENABLED` or point `DOCKER_HOST` to a socket proxy.
- A host API key with a stray space or line break was quoted in the error
  text on `/healthz`, `/api/state` and `/ws`. The key is trimmed now, and
  clients only get a fixed error category; details are in the log.
- External nodes show only scheme, host and port of their health-check URL
  instead of the full URL, which may contain credentials. Requested URLs are no
  longer logged.
- The device-list path reported by the router can no longer redirect the
  request to another host.
- GitHub Actions are pinned to commit SHAs, Playwright to a version, and the
  gitleaks download is checked against its SHA-256.

## [0.4.0] – 2026-12-22

Performance release: Orbit idles while nobody is watching.

### Added
- Idle mode: while no browser is connected, every source is polled only once
  per `poll.idle_seconds` (default 60, `0` = pause completely) instead of every
  3–15 s. The first client triggers an immediate refresh of all sources and
  gets its first image from fresh data. After the last client the normal pace
  continues for `poll.linger_seconds` (default 30). Existing `config.yaml`
  files keep working, the new keys are optional.
- `scripts/bench_idle.py` measures CPU time and upstream requests with and
  without a client against local mock servers.

### Changed
- Hidden browser tabs disconnect after 15 s and reconnect when they become
  visible again, so a forgotten tab no longer keeps the polling awake.
- If a source does not answer within 3 s after a pause, the scene is shown but
  marked as an error ("no fresh data yet") instead of passing for live.
- `/api/state` refreshes the sources first when Orbit was idle.
- External nodes are checked in parallel; one that is off no longer delays the
  others.
- Container stats are fetched with 4 instead of 8 parallel requests, which
  costs less CPU at about the same duration.

### Fixed
- The router device-list poll interval had no effect: the device list was
  fetched on every poll (5 s) instead of every 60 s.
- Host versions that allow GraphQL introspection: the generated query included
  `metrics { temperature }`, which spins up sleeping disks on every poll before
  API 4.37.6, plus `sizeLog` and `tailscaleStatus` (a `docker exec` per
  container). All three are no longer requested. Host 7.3 blocks
  introspection and was not affected.
- A client that vanished before its first image stayed registered until the
  next broadcast.

## [0.3.0] – 2026-12-19

First release outside the private preparation phase. Earlier tags (0.1.x,
0.2.x) were development snapshots and have been removed.

### Added
- Walkable 3D digital twin of the homelab (FastAPI + WebSocket + WebGL)
  with host, container-engine, TR-064 router and external-node collectors,
  demo mode, responsive glass HUD with touch action bar and bottom sheets,
  cache-busted frontend assets, CI (ruff, pytest, container build, gitleaks).
- Container image publishing to `ghcr.io/d-loibl/homelab-orbit`
  (amd64 + arm64) on pushes to `main` and on `v*` tags.
- Community Applications metadata: `ca_profile.xml`,
  `templates/homelab-orbit.xml`, `icon.png` (`scripts/make_icon.py`) and
  `docs/community-apps.md` (submission checklist + support-thread draft).
- `CONFIG_FILE` / `EXTERNAL_NODES_FILE` settings for custom configuration.
- Bilingual UI (German/English): `ORBIT_LANGUAGE=de|en` sets the default, a
  DE/EN button in the HUD switches live and remembers the choice per browser.
  Group labels, node status texts and `/healthz` follow the same language.

### Security
- Host allowlist and WebSocket `Origin` check against DNS rebinding and
  cross-site WebSocket hijacking; extra names via `ORBIT_ALLOWED_HOSTS`.
- Container-engine socket proxy `wollomatic/socket-proxy` (pinned by digest)
  with a method + path allowlist: only `GET /_ping`, `/version`,
  `/containers/json` and `/containers/<id>/stats`. Container inspect (env incl.
  secrets), logs and archives are no longer reachable. Verification script:
  `scripts/check_socket_proxy.py`.
- certifi 2026.11.20 (drops root CAs with compromised intermediates).

### Changed
- `ORBIT_HOST` / `ORBIT_PORT` take effect in the container image
  (`python -m app`); the health check follows the port.
- Brand names in visible texts (UI label, logs, docs) replaced with generic
  terms; configuration identifiers were unified in the Unreleased breaking
  cleanup.
- Dependencies: fastapi 0.168.3, httpx 0.29.0, pydantic 2.14.4,
  pydantic-settings 2.16.4, pyyaml 6.0.5.
- GitHub Actions: checkout v7, setup-uv v7, setup-qemu v4, setup-buildx v4,
  build-push v7, login v4, metadata v6.

### Fixed
- Host 7.3: host uptime was missing (the probe asked for the removed
  `info.memory`); added an `info { os { hostname uptime } }` variant. The log
  line for disabled GraphQL introspection now says it is expected on 7.x.
- Host API: `labels` and `networkSettings` were dropped from the
  introspection-built query, removing all service edges.
- Host API: probes failing on network errors are retried with backoff instead
  of staying "unsupported" until restart.
- A missing `CONFIG_FILE` / `EXTERNAL_NODES_FILE` (e.g. an empty `/config`
  volume) falls back to the bundled `config.yaml` / `external-nodes.yaml`
  instead of an empty configuration.
- Detail panel showed "no connections" in demo mode despite drawn edges.
- German UI texts use proper umlauts (legend showed "Geraete" instead of
  "Geräte", aria labels "schliessen" instead of "schließen").
- Groups panel close button stuck out past the panel edge.
- Screenshots workflow failed on release events; it now checks out `main`.
- Bundled 3D library license text and clone URL corrected.

### Removed
- Unused DNS-filter settings and their poll interval.
