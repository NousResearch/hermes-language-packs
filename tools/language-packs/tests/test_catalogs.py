"""Check the shipped data, not just temporary packs used by sync tests."""
import json
import re
from collections import Counter

import yaml

from packs import SURFACES, load_pack, save_pack
from sync import PACK, ROOT

_PLACEHOLDER = re.compile(r"\{[^}]+\}")

# Keys where some shipped translations legitimately omit (or, for web
# `env.notConfigured`, add) a placeholder instead of mirroring the English
# exactly, verified against hermes-agent at tools/language-packs/.source-sha:
# the desktop templates take two arguments and bundled wording drops one when
# the sentence already carries it, and web `{s}` is an optional plural suffix
# that languages without plural morphology omit. Everywhere else the
# placeholder multiset must match across languages exactly, or one language
# would render a literal `{name}` (or silently lose an argument).
_OPTIONAL_PLACEHOLDER_KEYS = {
    "desktop": {
        "settings.plugins.installModal.missingEnv",
        "settings.toolsets.webCapabilitySelectedMessage",
    },
    "web": {
        "config.fields",
        "env.keysCount",
        "env.notConfigured",
        "skills.resultCount",
        "skills.skillCount",
    },
}


def _languages():
    return yaml.safe_load((ROOT / "config.yaml").read_text(encoding="utf-8"))["languages"]


def test_catalogs_round_trip(tmp_path):
    manifest = yaml.safe_load((PACK / "plugin.yaml").read_text(encoding="utf-8"))
    languages = yaml.safe_load((ROOT / "config.yaml").read_text(encoding="utf-8"))["languages"]
    assert sorted(manifest["provides_locales"]) == sorted(languages)
    for lang in languages:
        for surface in SURFACES:
            data = load_pack(PACK, lang, surface)
            assert data, (lang, surface)
            for key, value in data.items():
                assert isinstance(key, str) and key
                if surface == "web" and isinstance(value, list):
                    assert all(isinstance(item, str) for item in value)
                else:
                    assert isinstance(value, str), (lang, surface, key)
            save_pack(tmp_path, lang, surface, data)
            assert load_pack(tmp_path, lang, surface) == data


def test_placeholder_multisets_match_across_languages():
    for surface in SURFACES:
        packs = {lang: load_pack(PACK, lang, surface) for lang in _languages()}
        keys = set().union(*(pack.keys() for pack in packs.values()))
        for key in sorted(keys - _OPTIONAL_PLACEHOLDER_KEYS.get(surface, set())):
            seen = {
                lang: Counter(_PLACEHOLDER.findall(pack[key]))
                for lang, pack in packs.items()
                if isinstance(pack.get(key), str)
            }
            expected = next(iter(seen.values()), Counter())
            for lang, found in seen.items():
                assert found == expected, (surface, key, lang, sorted(found.elements()))


def _assert_no_duplicate_yaml_keys(node, path=""):
    if isinstance(node, yaml.MappingNode):
        seen = set()
        for key_node, value_node in node.value:
            assert key_node.value not in seen, f"duplicate key {path}{key_node.value}"
            seen.add(key_node.value)
            _assert_no_duplicate_yaml_keys(value_node, f"{path}{key_node.value}.")
    elif isinstance(node, yaml.SequenceNode):
        for item in node.value:
            _assert_no_duplicate_yaml_keys(item, path)


def _object_without_duplicates(pairs):
    seen = set()
    for key, _value in pairs:
        assert key not in seen, f"duplicate key {key}"
        seen.add(key)
    return dict(pairs)


def test_no_duplicate_keys_in_shipped_catalog_files():
    # yaml.safe_load / json.loads silently keep the last of duplicate keys, so a
    # hand edit that repeats a key would drop a translation without any error.
    for lang in _languages():
        for surface in ("core", "tui", "desktop"):
            path = PACK / "locales" / (f"{lang}.yaml" if surface == "core" else f"{lang}.{surface}.yaml")
            _assert_no_duplicate_yaml_keys(yaml.compose(path.read_text(encoding="utf-8")))
        path = PACK / "web" / f"{lang}.json"
        json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=_object_without_duplicates)
