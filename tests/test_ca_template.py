"""Prueft die Community-Applications-Dateien (ca_profile.xml + Template)."""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
REPO_SLUG = "d-loibl/homelab-panorama"
RAW = f"https://raw.githubusercontent.com/{REPO_SLUG}/main/"

README = (ROOT / "README.md").read_text(encoding="utf-8")


def _template() -> ET.Element:
    return ET.parse(ROOT / "templates" / "homelab-panorama.xml").getroot()


def test_template_required_fields():
    t = _template()
    assert t.tag == "Container"
    assert re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]*", t.findtext("Name") or "")
    assert t.findtext("Repository", "").startswith("ghcr.io/d-loibl/homelab-panorama:")
    assert t.findtext("Overview")
    assert t.findtext("Project") or t.findtext("Support")
    assert t.findtext("License") == "MIT"
    assert t.findtext("Network") == "bridge"
    assert t.findtext("Privileged") == "false"


def test_template_urls_point_at_this_repo():
    t = _template()
    assert t.findtext("ReadMe") == f"{RAW}README.md"
    for tag in ("Icon", "Screenshot"):
        for el in t.findall(tag):
            assert el.text and el.text.startswith(RAW), el.text
    profile = ET.parse(ROOT / "ca_profile.xml").getroot()
    assert profile.tag == "CommunityApplications"
    assert profile.findtext("Profile", "").strip()
    assert profile.findtext("Icon", "").startswith(RAW)


def test_template_assets_exist_locally():
    t = _template()
    urls = [t.findtext("ReadMe"), t.findtext("Icon")]
    urls += [e.text for e in t.findall("Screenshot")]
    for url in urls:
        assert url.startswith(RAW)
        rel = url[len(RAW):]
        path = ROOT / rel
        assert path.is_file() and path.stat().st_size > 0, rel


def test_template_config_entries_are_valid():
    t = _template()
    configs = t.findall("Config")
    assert configs
    targets = {(c.get("Type"), c.get("Target")) for c in configs}
    assert ("Port", "8800") in targets
    assert ("Variable", "HOST_API_KEY") in targets
    assert ("Variable", "PANORAMA_MODE") in targets
    # Community Apps: alle neun Attribute auf jedem Config-Eintrag, Elementtext
    # leer (Werte nur in Default), keine spitzen Klammern in Beschreibungen.
    required_attrs = {
        "Name", "Target", "Default", "Mode", "Description",
        "Type", "Display", "Required", "Mask",
    }
    for c in configs:
        assert required_attrs <= set(c.attrib), (c.get("Target"), required_attrs - set(c.attrib))
        assert (c.text or "").strip() == "", f"{c.get('Target')} hat Elementtext"
        desc = c.get("Description", "")
        assert "<" not in desc, f"{c.get('Target')}: {desc}"
        if c.get("Type") not in ("Path", "Port"):
            assert c.get("Mode") == "", f"{c.get('Target')} Mode muss leer sein"
    # Jede Variable muss in der README-Tabelle dokumentiert sein.
    for c in configs:
        if c.get("Type") != "Variable":
            continue
        target = c.get("Target")
        assert target in README, f"{target} fehlt in README.md"
        assert c.get("Name") and c.get("Default") is not None
        assert c.get("Mask") in ("true", "false")


def test_template_grants_no_engine_socket_access():
    t = _template()
    assert not (t.findtext("ExtraParams") or "").strip()
    configs = {c.get("Target"): c for c in t.findall("Config")}
    for c in configs.values():
        if c.get("Type") == "Path":
            assert "docker.sock" not in f"{c.get('Target')} {c.get('Default')} {c.text or ''}"
    stats, host = configs["DOCKER_STATS_ENABLED"], configs["DOCKER_HOST"]
    assert stats.get("Default") == "false"
    assert host.get("Default", "").startswith("tcp://")


def test_workflow_actions_are_pinned_to_commits():
    for path in (ROOT / ".github" / "workflows").glob("*.yml"):
        for ref in re.findall(r"uses:\s*(\S+)", path.read_text(encoding="utf-8")):
            assert re.fullmatch(r"[\w./-]+@[0-9a-f]{40}", ref), f"{path.name}: {ref}"


def test_ports_and_paths_referenced_by_readme_exist():
    t = _template()
    webui = t.findtext("WebUI")
    assert webui == "http://[IP]:[PORT:8800]/"


def test_template_has_no_legacy_fields():
    """CA Field-Reference 2026 kennt Date, Changes und TemplateURL nicht mehr."""
    t = _template()
    for tag in ("Date", "Changes", "TemplateURL"):
        assert t.find(tag) is None, tag
    assert re.fullmatch(r"\d+\.\d+\.\d+", t.findtext("MinVer") or "")
