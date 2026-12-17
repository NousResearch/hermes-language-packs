"""Merge an ``export_desktop.mts`` run into the Desktop packs, then reuse translations, without a model call.

    cd <core>/apps/desktop && npx tsx <pack>/tools/language-packs/scripts/export_desktop.mts --core <core> --out <dir>
    python scripts/regenerate_desktop.py --core <core> --ref HEAD --exported <dir> [--langs de ja]

Per language:
  1. fill only missing keys with a known English source and a mechanically valid translation;
  2. every Desktop key still missing takes this language's translation of the same English from any
     surface, exactly as ``sync.py`` reuses one (its dry run, so nothing is translated or judged).
``plugin.yaml``'s patch version moves when a catalog changes. ``.source-sha`` stays: the next sync
compares English from the last synced core commit, so strings whose English changed since are
still retranslated.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import yaml

import sync
from extract_english import english, resolve
from checks import check
from packs import load_pack, overlay_source, save_pack

SURFACE = "desktop"


def source_english(head: dict[str, str], key: str) -> str | None:
    return head.get(key, overlay_source(head, key))


def merge(lang: str, exported: dict[str, str], head: dict[str, str]) -> dict:
    pack = load_pack(sync.PACK, lang, SURFACE)
    stats = {"exported": len(exported), "added": 0, "invalid": 0, "untracked": 0}
    for key, text in exported.items():
        if key in pack:
            continue
        en = source_english(head, key)
        if en is None:
            stats["untracked"] += 1
        elif check(en, text):
            stats["invalid"] += 1
        else:
            stats["added"] += 1
            pack[key] = text
    if stats["added"]:
        save_pack(sync.PACK, lang, SURFACE, pack)
    return stats


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--core", type=Path, required=True)
    parser.add_argument("--ref", default="HEAD")
    parser.add_argument("--exported", type=Path, required=True, help="export_desktop.mts --out directory")
    parser.add_argument("--langs", nargs="*")
    args = parser.parse_args()
    config = yaml.safe_load((sync.ROOT / "config.yaml").read_text())
    langs = args.langs or list(config["languages"])
    base_sha = (sync.ROOT / ".source-sha").read_text().strip()
    head_sha = resolve(args.core, args.ref)
    if (args.exported / "revision").read_text().strip() != head_sha:
        parser.error("Desktop export and English revision differ")
    base, head = english(args.core, base_sha), english(args.core, head_sha)
    before = {lang: load_pack(sync.PACK, lang, SURFACE) for lang in langs}
    report: dict[str, dict] = {"english": {"base": base_sha, "head": head_sha, SURFACE: len(head[SURFACE])}}
    for lang in langs:
        path = args.exported / f"{lang}.desktop.yaml"
        exported = {str(k): v for k, v in (yaml.safe_load(path.read_text(encoding="utf-8")) or {}).items()} if path.is_file() else {}
        stats = merge(lang, exported, head[SURFACE])
        result = sync.sync_language(lang, config, head, base, {}, dry_run=True)
        reused = {sid.split(":", 1)[1]: text for sid, text in result.reused.items() if sid.startswith(f"{SURFACE}:")}
        pack = load_pack(sync.PACK, lang, SURFACE)
        reused = {k: v for k, v in reused.items() if k not in pack and not check(head[SURFACE][k], v)}
        if reused:
            pack.update(reused)
            save_pack(sync.PACK, lang, SURFACE, pack)
        report[lang] = {**stats, "reused": len(reused), "before": len(before[lang]), "after": len(pack)}
    if any(report[lang]["after"] > report[lang]["before"] for lang in langs):
        sync._bump_version()
    print(json.dumps(report, indent=1))


if __name__ == "__main__":
    main()
