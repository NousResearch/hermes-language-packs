"""The pure-Python parts of English extraction: flattening and the node_modules
stubs that let the Desktop copy modules evaluate without real packages.

The bun/git-archive half of `extract_english.english()` needs a hermes-agent
checkout and stays covered only by the CI preview; everything `_stub_packages`
decides (which specifiers get stubs, where, exporting what) is exercised here
against a synthetic `apps/` tree.
"""

import json

from extract_english import _stub_packages, flatten


def test_flatten_nested_dicts_and_leaf_values():
    assert flatten({"a": {"b": "x", "c": {"d": "y"}}, "e": "z"}) == {"a.b": "x", "a.c.d": "y", "e": "z"}
    # Non-dict leaves pass through untouched (web packs carry string arrays).
    assert flatten({"a": ["s", "t"]}) == {"a": ["s", "t"]}
    assert flatten(None) == {}
    assert flatten({}) == {}


def _tree(root):
    (root / "apps/desktop/src").mkdir(parents=True)
    (root / "apps/desktop/src/a.ts").write_text(
        "import React, { useState, useEffect as fx } from 'react'\n"
        "import { debounce } from 'lodash-es'\n"
        "import type { Foo } from 'typepkg'\n"
        "import { helper } from '@hermes/shared'\n"
        "import { thing } from '@scope/pkg/sub/deep'\n"
        "import pic from 'assets/logo.svg'\n"
        "import { dist } from 'filepkg/dist.js'\n"
        "import { z } from 'querypkg?url'\n"
        "import './local.css'\n"
        "import { q } from '@/alias'\n"
        "export { exported } from 'otherpkg'\n"
    )
    (root / "apps/shared").mkdir(parents=True, exist_ok=True)
    (root / "apps/shared/e.tsx").write_text("import { s } from 'sharedpkg'\n")
    (root / "outside").mkdir(parents=True, exist_ok=True)
    (root / "outside/c.ts").write_text("import { o } from 'outsidepkg'\n")
    return root / "node_modules"


def test_stub_packages(tmp_path):
    modules = _tree(tmp_path)
    _stub_packages(tmp_path)

    def read(*parts):
        return modules.joinpath(*parts).read_text(encoding="utf-8")

    # Package roots get a minimal ESM package.json; scoped packages nest.
    assert json.loads(read("react/package.json")) == {"name": "react", "type": "module", "main": "index.js"}
    assert json.loads(read("@scope/pkg/package.json"))["name"] == "@scope/pkg"

    # Named imports become stub exports (aliases resolve to the imported name);
    # the default export always comes from the stub body itself.
    assert "export const useState = stub" in read("react/index.js")
    assert "export const useEffect = stub" in read("react/index.js")
    assert "export const debounce = stub" in read("lodash-es/index.js")
    assert "export const exported = stub" in read("otherpkg/index.js")
    assert "export const s = stub" in read("sharedpkg/index.js")

    # Type-only imports still stub the package, but export nothing by that name.
    assert "export const Foo" not in read("typepkg/index.js")

    # Subpaths, explicit extensions, queries and scoped deep paths.
    assert (modules / "@scope/pkg/sub/deep.js").is_file()
    assert (modules / "filepkg/dist.js").is_file()
    assert not (modules / "filepkg/dist.js.js").exists()
    assert (modules / "querypkg/index.js").is_file()

    # Assets stub to empty files, never to JS.
    assert read("assets/logo.svg") == ""

    # The JSX runtimes are always stubbed with their named exports.
    for runtime in ("jsx-runtime", "jsx-dev-runtime"):
        assert "export const Fragment = stub" in read(f"react/{runtime}.js")

    # App-local specifiers and files outside apps/ are not third-party packages.
    assert not (modules / "@hermes").exists()
    assert not (modules / "outsidepkg").exists()
    assert not (modules / "local.css").exists()
