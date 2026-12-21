"""Reading and writing the pack files and the per-key state ledger.

locales/<lang>.yaml       core strings, nested YAML (what agent.i18n.t reads)
locales/<lang>.tui.yaml   TUI strings, one flat ``dotted.key: text`` map
state/<lang>.json         per ``surface:key``: hash of the English it was translated from, and who wrote it
"""

from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path

import yaml

from extract_english import flatten

SURFACES = ("core", "tui", "desktop", "web")
HUMAN = "human"
REDESIGN_CATALOG = "redesign.catalog."


def overlay_source(english: dict[str, str], key: str) -> str | None:
    """English under a locale-only redesign wording: ``redesign.catalog.<k>`` that the English
    redesign overlay does not reword, so it is not in ``english`` itself. Desktop renders it over
    catalog key ``k``. Such keys come only from a former bundled overlay (``export_desktop.mts``):
    the sync keeps them while ``k``'s English holds and never translates one, since every catalog
    key would qualify. None for any other key."""
    if key in english or not key.startswith(REDESIGN_CATALOG):
        return None
    return english.get(key[len(REDESIGN_CATALOG):])


CASE = "#"
# The ``english()`` entry holding Desktop functions that are no template, by key (``case_source``).
CASE_SOURCES = "desktop_cases"
CONDITION = re.compile(r"([0-9]+)(?:=-?[0-9]+|:(?:zero|one|two|few|many|other|none))")
POSITIONAL = re.compile(r"\{([0-9]+)\}")


def case_parts(key: str) -> tuple[str, str] | None:
    """``("cron.count", "0:one")`` for a Desktop case line ``cron.count#0:one``: one wording of a
    function message, chosen by its call arguments (Hermes ``messageFromCases``). None for any
    other key."""
    base, sep, case = key.partition(CASE)
    return (base, case) if sep and base else None


def case_source(english: dict[str, str], cases: dict[str, str], key: str) -> str | None:
    """What a case line follows: the English of its function, as ``extract_english`` fingerprints
    a function that is no template (``cases``), or its template text. A ``redesign.catalog.<k>``
    case falls back to ``k`` like ``overlay_source``. None when no such English exists."""
    parts = case_parts(key)
    if parts is None:
        return None
    base = parts[0]
    candidates = [base] + ([base[len(REDESIGN_CATALOG):]] if base.startswith(REDESIGN_CATALOG) else [])
    for name in candidates:
        for source in (cases, english):
            if name in source:
                return source[name]
    return None


def case_arity(source: str) -> int:
    """How many arguments the English function takes, from its ``case_source``."""
    try:
        return int(json.loads(source)["arity"])
    except (ValueError, TypeError, KeyError):
        return max((int(i) + 1 for i in POSITIONAL.findall(source)), default=0)


def english_hash(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()[:12]


def pack_path(root: Path, lang: str, surface: str) -> Path:
    if surface == "web":
        return root / "web" / f"{lang}.json"
    return root / "locales" / (f"{lang}.yaml" if surface == "core" else f"{lang}.{surface}.yaml")


def _unflatten(flat: dict[str, str]) -> dict:
    tree: dict = {}
    for key in sorted(flat):
        node = tree
        *parents, leaf = key.split(".")
        for depth, part in enumerate(parents):
            existing = node.get(part)
            if existing is None:
                existing = node[part] = {}
            elif not isinstance(existing, dict):
                # A flat key cannot be both a leaf and a parent of another key:
                # nested catalogs (core, web) have no way to carry both.
                prefix = ".".join(parents[:depth + 1])
                raise ValueError(f"catalog key {key!r} collides with leaf key {prefix!r}")
            node = existing
        node[leaf] = flat[key]
    return tree


# Hermes reads packs as YAML 1.1, where a bare y / n / on / off / yes / no is a boolean and 1.0 a number.
# PyYAML writes a bare `y`, which Hermes then rejects as a non-text value: quote anything ambiguous.
_AMBIGUOUS = re.compile(r"(?i)y|n|yes|no|on|off|true|false|null|~|[-+]?(\d[\d_]*)?(\.\d*)?([eE][-+]?\d+)?|0x[0-9a-f]+|0o?[0-7]+")


class _PackDumper(yaml.SafeDumper):
    pass


def _represent_str(dumper: yaml.SafeDumper, value: str):
    style = '"' if (_AMBIGUOUS.fullmatch(value) or value != value.strip()) else None
    return dumper.represent_scalar("tag:yaml.org,2002:str", value, style=style)


_PackDumper.add_representer(str, _represent_str)


def load_pack(root: Path, lang: str, surface: str) -> dict[str, str]:
    path = pack_path(root, lang, surface)
    if not path.is_file():
        return {}
    if surface == "web":
        return flatten(json.loads(path.read_text(encoding="utf-8")))
    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    return flatten(data) if surface == "core" else {str(k): v for k, v in data.items()}


def save_pack(root: Path, lang: str, surface: str, flat: dict[str, str]) -> None:
    path = pack_path(root, lang, surface)
    path.parent.mkdir(parents=True, exist_ok=True)
    if surface == "web":
        path.write_text(json.dumps(_unflatten(flat), ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
        return
    data = _unflatten(flat) if surface == "core" else dict(sorted(flat.items()))
    path.write_text(yaml.dump(data, Dumper=_PackDumper, allow_unicode=True, sort_keys=False, width=10_000), encoding="utf-8")


def load_state(root: Path, lang: str) -> dict[str, str]:
    """Keys a person fixed: ``"<surface>:<key>" -> hash of the English they fixed it against``.

    Machine translations need no ledger: whether one is stale follows from the English at
    ``.source-sha`` versus the new commit, and a skipped key is simply absent from the pack."""
    path = root / "state" / f"{lang}.json"
    return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}


def save_state(root: Path, lang: str, humans: dict[str, str]) -> None:
    path = root / "state" / f"{lang}.json"
    if not humans:
        path.unlink(missing_ok=True)
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(dict(sorted(humans.items())), ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
