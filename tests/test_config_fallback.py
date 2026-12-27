"""Fehlende CONFIG_FILE/EXTERNAL_NODES_FILE fallen auf die Image-Defaults zurueck."""

from __future__ import annotations

from app import config


def _clear_caches() -> None:
    config.get_settings.cache_clear()
    config.get_config.cache_clear()
    config.get_external_nodes.cache_clear()


def test_missing_config_file_uses_bundled_default(monkeypatch, tmp_path):
    monkeypatch.setenv("CONFIG_FILE", str(tmp_path / "missing.yaml"))
    _clear_caches()
    try:
        assert "groups" in config.get_config()
        assert config.get_config()["layout"]["pinned"]["unraid"] == [0, 0, 0]
    finally:
        monkeypatch.delenv("CONFIG_FILE")
        _clear_caches()


def test_existing_config_file_wins(monkeypatch, tmp_path):
    custom = tmp_path / "config.yaml"
    custom.write_text("groups:\n  only:\n    label: Only\n", encoding="utf-8")
    monkeypatch.setenv("CONFIG_FILE", str(custom))
    _clear_caches()
    try:
        assert list(config.get_config()["groups"]) == ["only"]
    finally:
        monkeypatch.delenv("CONFIG_FILE")
        _clear_caches()


def test_missing_external_nodes_file_uses_bundled_default(monkeypatch, tmp_path):
    monkeypatch.setenv("EXTERNAL_NODES_FILE", str(tmp_path / "missing.yaml"))
    _clear_caches()
    try:
        assert isinstance(config.get_external_nodes(), list)
    finally:
        monkeypatch.delenv("EXTERNAL_NODES_FILE")
        _clear_caches()
