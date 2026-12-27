"""Konfiguration: Secrets/Betrieb aus Env, Struktur aus YAML."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml
from pydantic_settings import BaseSettings, SettingsConfigDict

ROOT = Path(__file__).resolve().parent.parent


class Settings(BaseSettings):
    """Alles, was pro Umgebung anders ist. Kommt aus .env bzw. Compose-Env."""

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    panorama_mode: str = "demo"  # live | demo

    host_url: str = "http://host.local/graphql"
    host_api_key: str = ""
    host_verify_tls: bool = True

    # Per-Container-Metriken: die Host-API liefert dafuer nichts, deshalb
    # direkt an der Container-Engine. unix:// wenn Panorama auf demselben Host laeuft.
    docker_stats_enabled: bool = True
    docker_host: str = "unix:///var/run/docker.sock"

    router_url: str = "http://router.local:49000"
    router_enabled: bool = True
    # Nur fuer die Geraeteliste noetig; WAN-Durchsatz geht ohne.
    router_username: str = ""
    router_password: str = ""

    panorama_host: str = "0.0.0.0"
    panorama_port: int = 8800
    # Sprache der Oberflaeche und der Server-Texte: de | en. Der Browser kann
    # jederzeit umschalten, diese Variable setzt nur den Default.
    panorama_language: str = "de"
    # Zusaetzlich erlaubte Host-Namen (Komma-Liste, Wildcards wie
    # `*.example.com`, `*` schaltet die Pruefung ab). IPs, localhost und
    # lokale Namen (tower, *.local, *.lan, *.home.arpa) gehen immer.
    # Details: app/security.py.
    panorama_allowed_hosts: str = ""
    log_level: str = "INFO"

    config_file: Path = ROOT / "config.yaml"
    external_nodes_file: Path = ROOT / "external-nodes.yaml"

    @property
    def demo(self) -> bool:
        return self.panorama_mode.lower() == "demo"


def _load_yaml(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {}
    with path.open("r", encoding="utf-8") as fh:
        return yaml.safe_load(fh) or {}


# Liegt die per CONFIG_FILE/EXTERNAL_NODES_FILE gesetzte Datei nicht vor (z.B.
# leeres /config-Volume im Container), greifen die mitgelieferten Defaults aus
# dem Image statt einer leeren Konfiguration.
def _bundled_fallback(configured: Path, bundled: Path) -> Path:
    return configured if configured.exists() else bundled


@lru_cache
def get_settings() -> Settings:
    return Settings()


@lru_cache
def get_config() -> dict[str, Any]:
    """Inhalt von config.yaml (Gruppen, Layout, Poll-Intervalle)."""
    path = _bundled_fallback(get_settings().config_file, ROOT / "config.yaml")
    return _load_yaml(path)


@lru_cache
def get_external_nodes() -> list[dict[str, Any]]:
    path = _bundled_fallback(
        get_settings().external_nodes_file, ROOT / "external-nodes.yaml"
    )
    data = _load_yaml(path)
    return data.get("external_nodes") or []


def poll_interval(name: str, default: float) -> float:
    return float(get_config().get("poll", {}).get(name, default))
