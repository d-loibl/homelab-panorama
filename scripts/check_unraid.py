#!/usr/bin/env python3
"""Phase-1-Gegenpruefung: zeigt, was die Unraid-API wirklich hergibt.

    uv run scripts/check_unraid.py          # Container-Tabelle
    uv run scripts/check_unraid.py --schema # zusaetzlich Schema + gebaute Query
"""

from __future__ import annotations

import argparse
import asyncio
import logging
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.collectors.unraid import UnraidClient
from app.config import get_settings

DIM, BOLD, GREEN, RED, YELLOW, RESET = (
    "\033[2m", "\033[1m", "\033[32m", "\033[31m", "\033[33m", "\033[0m",
)


def fmt_bytes(n: int | None) -> str:
    if not n:
        return "-"
    for unit in ("B", "K", "M", "G", "T"):
        if n < 1024:
            return f"{n:.0f}{unit}"
        n /= 1024
    return f"{n:.0f}P"


async def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--schema", action="store_true", help="Schema-Details + Query zeigen")
    parser.add_argument("--debug", action="store_true")
    args = parser.parse_args()

    logging.basicConfig(
        level=logging.DEBUG if args.debug else logging.INFO,
        format="%(levelname)-7s %(name)s: %(message)s",
    )

    s = get_settings()
    print(f"{BOLD}Unraid{RESET} {s.unraid_url}")
    if not s.unraid_api_key:
        print(f"{RED}UNRAID_API_KEY ist leer.{RESET} .env anlegen: cp .env.example .env")
        return 2

    client = UnraidClient(s.unraid_url, s.unraid_api_key, s.unraid_verify_tls)
    try:
        try:
            schema = await client.discover()
        except PermissionError as exc:
            print(f"{RED}{exc}{RESET}")
            print(f"{DIM}API-Key erzeugen: Unraid-Webgui -> Settings -> Management Access "
                  f"-> API Keys{RESET}")
            return 2
        except Exception as exc:  # noqa: BLE001
            print(f"{RED}Verbindung fehlgeschlagen:{RESET} {exc}")
            return 2

        if schema is None:
            # Unraid 7.3 erlaubt keine Introspection - dann wurde die Query
            # durch Abtasten der einzelnen Bloecke zusammengesetzt.
            print(f"{GREEN}verbunden{RESET} - {YELLOW}ohne Introspection{RESET}, "
                  f"Query per Feldprobe zusammengesetzt\n")
        else:
            print(f"{GREEN}verbunden{RESET} - {len(schema.types)} Typen im Schema\n")

        if args.schema and schema is None:
            print(f"{BOLD}Verwendete Query:{RESET}\n{DIM}{client._query}{RESET}\n")
        elif args.schema:
            path = client._find_container_path(schema)
            if path:
                _, _, ctype = path
                print(f"{BOLD}Felder von {ctype}:{RESET}")
                for name, field in schema.fields(ctype).items():
                    kind, tname = (field.get("type", {}).get("kind"), None)
                    from app.collectors.unraid import _unwrap

                    kind, tname = _unwrap(field["type"])
                    print(f"  {name:<22} {DIM}{kind}:{tname}{RESET}")
                print()
            print(f"{BOLD}Root-Felder der Query:{RESET}")
            print("  " + ", ".join(sorted(schema.fields(schema.query_type))) + "\n")
            print(f"{BOLD}Gebaute Query:{RESET}\n{DIM}{client._query}{RESET}\n")

        snap = await client.fetch()
        if not snap.ok:
            print(f"{RED}Abruf fehlgeschlagen:{RESET} {snap.error}")
            return 1

        h = snap.host
        print(
            f"{BOLD}Host{RESET} {h.name}  cpu={h.cpu_percent}%  mem={h.mem_percent}% "
            f"({fmt_bytes(h.mem_total_bytes)})  array={h.array_state}  "
            f"disks={h.disks_healthy}/{h.disks_total}"
        )
        print(f"\n{BOLD}{len(snap.containers)} Container{RESET}")
        print(f"{DIM}{'NAME':<26}{'STATE':<10}{'CPU%':>7}{'MEM%':>7}{'MEM':>8}  IMAGE{RESET}")
        for c in sorted(snap.containers, key=lambda c: (not c.running, c.name)):
            colour = GREEN if c.running else DIM
            cpu = f"{c.cpu_percent:.1f}" if c.cpu_percent is not None else "-"
            mem = f"{c.mem_percent:.1f}" if c.mem_percent is not None else "-"
            print(
                f"{colour}{c.name[:25]:<26}{c.state[:9]:<10}{cpu:>7}{mem:>7}"
                f"{fmt_bytes(c.mem_bytes):>8}{RESET}  {DIM}{c.image[:44]}{RESET}"
            )

        missing = [
            label
            for label, val in (
                ("CPU% pro Container", any(c.cpu_percent is not None for c in snap.containers)),
                ("RAM pro Container", any(c.mem_percent is not None or c.mem_bytes
                                          for c in snap.containers)),
                ("Host-CPU", h.cpu_percent is not None),
            )
            if not val
        ]
        if missing:
            print(f"\n{YELLOW}Nicht geliefert:{RESET} {', '.join(missing)}")
            print(f"{DIM}-> mit --schema pruefen, wie die Felder in deiner Version heissen.{RESET}")
        return 0
    finally:
        await client.aclose()


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
