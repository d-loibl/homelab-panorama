# Community Applications – Submission

Status: **submitted 2026-12-27, auto-approved** (`auto_approved`, no manual
review). Repository and GHCR package are public; the app appears in Community
Applications once the CA index refreshes.

## Files in this repo

| File | Purpose |
|---|---|
| `ca_profile.xml` | Maintainer profile shown in Community Apps |
| `templates/homelab-panorama.xml` | Container app template (`<Container version="2">`) |
| `icon.png` | 512×512 app icon (AI-generated, NanoGPT `nano-banana-3`) |
| `.github/workflows/release.yml` | Builds and pushes `ghcr.io/d-loibl/homelab-panorama` (amd64 + arm64) |
| `tests/test_ca_template.py` | CI guard: required tags, raw URLs, assets, documented env vars |

## Before submitting (checklist)

1. **Push `main`** so the release workflow runs and the image exists:
   `ghcr.io/d-loibl/homelab-panorama:latest` (plus `:X.Y.Z` tags on `v*` tags).
2. **Make the repository public** (`gh repo edit d-loibl/homelab-panorama --visibility public`).
   `raw.githubusercontent.com/...` URLs in `ca_profile.xml` and the template
   return 404 while it is private.
3. **Make the GHCR package public** (GitHub → Packages → `homelab-panorama` →
   Package settings → Change visibility → Public). Packages created from a
   private repo stay private, and CA validation / users cannot pull them.
4. **Optional: cut a release tag** (`git tag vX.Y.Z && git push origin vX.Y.Z`,
   bump `pyproject.toml` and `CHANGELOG.md`). The template has no `Date` /
   `Changes` tags anymore; Community Apps re-reads the template from the repo.
5. **Optional: create a support thread** on <https://forums.unraid.net> (Apps /
   Containers, English) and put the URL into `<Support>` (replaces the GitHub
   issues URL) and `<Forum>` in `ca_profile.xml`. GitHub issues (current
   `<Support>`/`<Project>`) is accepted by CA; a forum thread is recommended
   for visibility.
6. **Validate + Scan + Submit** at <https://ca.unraid.net/submit/new> with the
   GitHub repository URL (Community Apps account login, 2FA on GitHub
   required). Fix whatever the validator reports, then submit. No separate
   forum/Asana step.

## Template rules checked (CA field reference 2026)

- `<Name>` is also the container name: only letters, numbers, dots, dashes and
  underscores → `Homelab-Panorama`.
- Every `<Config>` carries all nine attributes; `Mode` is empty for variables
  (and `tcp`/`rw` for the port/path). Values live only in `Default`, the
  element text is empty.
- No legacy `Date`, `Changes` or `TemplateURL` tags; `<MinVer>` is three-part
  (`6.12.0`).
- Descriptions are plain text: no angle-bracket placeholders (use `SERVER-IP`).
- `ca_profile.xml` describes the maintainer (`<Profile>`), not the app; an app
  icon can serve as the profile picture.

## Notes for the reviewer (and pitfalls we already handled)

- **LAN only, no auth** – stated in `Overview` and `README`. Socket and WebUI
  stay on the LAN, never exposed.
- **Container-engine socket** – the template does not mount
  `/var/run/docker.sock` and adds no extra group: socket access is root on the
  host, and a read-only mount does not limit API calls. Per-container CPU/RAM
  is therefore off by default. It needs the filtering
  `wollomatic/socket-proxy`, a second container that a single CA template
  cannot express; `README.md` describes the setup.
- **Config folder** – `/config` is optional. If the user does not place
  `config.yaml` / `external-nodes.yaml` there, Panorama falls back to the bundled
  defaults (`CONFIG_FILE` / `EXTERNAL_NODES_FILE`).
- **Category** – `Tools:System Network:Other`; refine with the *Application
  Categorizer* plugin if the validator suggests better categories.
- **UI language** – bilingual (German/English). `PANORAMA_LANGUAGE` (template
  default `en`) sets the default for visitors, a DE/EN button in the HUD
  switches live and remembers the choice per browser. Screenshots are English.

## Support thread draft

> **Homelab Panorama – walkable 3D digital twin of your homelab**
>
> Homelab Panorama turns your server into a walkable 3D scene: internet uplink,
> router, the host and every container as glowing nodes, with particle flows
> along service edges and real per-container CPU/RAM load.
>
> **What it shows**
> - Host, containers and VMs from the host GraphQL API (read-only API key)
> - Optional per-container CPU/RAM from the container engine (through a filtering socket proxy)
> - WAN throughput (and optionally LAN devices) from a TR-064 capable router
> - Optional external health checks (e.g. a second box)
> - Demo mode with a synthetic lab – try it without any credentials
>
> **Install**
> Community Applications → search for "Homelab Panorama" (or add the template
> manually). Install with defaults shows the demo lab right away. For live
> data, create a read-only host API key under *Settings → Management Access →
> API Keys* (containers, system info, array) and paste it into the template -
> the host API and the router are then detected automatically from the
> address you open the WebUI with.
>
> **Important**
> Panorama has **no login**. Run it on your LAN or behind your VPN / an
> authenticated reverse proxy. Do not expose it to the internet. For a custom
> hostname behind a reverse proxy, add it to `PANORAMA_ALLOWED_HOSTS`.
>
> **Links**
> - Source / docs: https://github.com/d-loibl/homelab-panorama
> - Changelog: https://github.com/d-loibl/homelab-panorama/releases
> - Issues: https://github.com/d-loibl/homelab-panorama/issues
>
> Feedback, bug reports and feature wishes are welcome in this thread.
