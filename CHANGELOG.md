# Changelog

All notable changes to this project are documented here.
The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and the project uses [Semantic Versioning](https://semver.org/).

## [Unreleased]

## [0.4.2] – 2026-12-27

Public-release cleanup on a fresh repository history.

### Changed
- Public-release prep: all repository, README, workflow, GHCR and Community
  Apps references now use the canonical account `d-loibl`; added a trademark
  disclaimer and completed the third-party licence list (`THIRD_PARTY.md`).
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
- The Unraid template no longer mounts the Docker socket or adds group 0, which
  amounted to root on the host. Per-container CPU/RAM is off there by default
  and needs the socket proxy (see README). **Containers already installed from
  the template keep the old settings:** remove the Docker socket path and
  `--group-add 0` (Extra Parameters) by hand, then turn off
  `DOCKER_STATS_ENABLED` or point `DOCKER_HOST` to a socket proxy.
- An Unraid API key with a stray space or line break was quoted in the error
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
- Docker stats are fetched with 4 instead of 8 parallel requests, which costs
  less CPU at about the same duration.

### Fixed
- `poll.fritzbox_clients_seconds` had no effect: the router's device list was
  fetched on every poll (5 s) instead of every 60 s.
- Unraid versions that allow GraphQL introspection: the generated query
  included `metrics { temperature }`, which spins up sleeping disks on every
  poll before Unraid API 4.37.6, plus `sizeLog` and `tailscaleStatus` (a
  `docker exec` per container). All three are no longer requested. Unraid 7.3
  blocks introspection and was not affected.
- A client that vanished before its first image stayed registered until the
  next broadcast.

## [0.3.0] – 2026-12-19

First release outside the private preparation phase. Earlier tags (0.1.x,
0.2.x) were development snapshots and have been removed.

### Added
- Walkable 3D digital twin of the homelab (FastAPI + WebSocket + Three.js)
  with Unraid, Docker, TR-064 router and external-node collectors, demo mode,
  responsive glass HUD with touch action bar and bottom sheets, cache-busted
  frontend assets, CI (ruff, pytest, Docker build, gitleaks).
- Docker image publishing to `ghcr.io/d-loibl/homelab-orbit`
  (amd64 + arm64) on pushes to `main` and on `v*` tags.
- Community Applications metadata: `ca_profile.xml`,
  `templates/homelab-orbit.xml`, `icon.png` (`scripts/make_icon.py`) and
  `docs/unraid-ca.md` (submission checklist + support-thread draft).
- `CONFIG_FILE` / `EXTERNAL_NODES_FILE` settings for custom configuration.
- Bilingual UI (German/English): `ORBIT_LANGUAGE=de|en` sets the default, a
  DE/EN button in the HUD switches live and remembers the choice per browser.
  Group labels, node status texts and `/healthz` follow the same language.

### Security
- Host allowlist and WebSocket `Origin` check against DNS rebinding and
  cross-site WebSocket hijacking; extra names via `ORBIT_ALLOWED_HOSTS`.
- Docker socket proxy `wollomatic/socket-proxy` (pinned by digest) with a
  method + path allowlist: only `GET /_ping`, `/version`, `/containers/json`
  and `/containers/<id>/stats`. Container inspect (env incl. secrets), logs and
  archives are no longer reachable. Verification script:
  `scripts/check_socket_proxy.py`.
- certifi 2026.11.20 (drops root CAs with compromised intermediates).

### Changed
- `ORBIT_HOST` / `ORBIT_PORT` take effect in the Docker image (`python -m app`);
  the health check follows the port.
- Brand names in visible texts (UI label, logs, docs) replaced with "router";
  env vars, host name, module and TR-064 identifiers are unchanged.
- Dependencies: fastapi 0.168.3, httpx 0.29.0, pydantic 2.14.4,
  pydantic-settings 2.16.4, pyyaml 6.0.5.
- GitHub Actions: checkout v7, setup-uv v7, setup-qemu v4, setup-buildx v4,
  build-push v7, login v4, metadata v6.

### Fixed
- Unraid 7.3: host uptime was missing (the probe asked for the removed
  `info.memory`); added an `info { os { hostname uptime } }` variant. The log
  line for disabled GraphQL introspection now says it is expected on 7.x.
- Unraid: `labels` and `networkSettings` were dropped from the
  introspection-built query, removing all service edges.
- Unraid: probes failing on network errors are retried with backoff instead
  of staying "unsupported" until restart.
- A missing `CONFIG_FILE` / `EXTERNAL_NODES_FILE` (e.g. an empty `/config`
  volume) falls back to the bundled `config.yaml` / `external-nodes.yaml`
  instead of an empty configuration.
- Detail panel showed "no connections" in demo mode despite drawn edges.
- German UI texts use proper umlauts (legend showed "Geraete" instead of
  "Geräte", aria labels "schliessen" instead of "schließen").
- Groups panel close button stuck out past the panel edge.
- Screenshots workflow failed on release events; it now checks out `main`.
- three.js license text and clone URL corrected.

### Removed
- Unused `ADGUARD_*` settings and `poll.adguard_seconds`.
