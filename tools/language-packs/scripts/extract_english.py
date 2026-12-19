"""English source strings from a hermes-agent commit, flattened per surface.

core:    ``locales/en.yaml`` (nested YAML, ``{name}`` placeholders).
tui:     ``ui-tui/src/i18n/en.ts`` evaluated with bun; a function leaf ``(a, b) => ...`` is rendered with
         ``{0}``, ``{1}``, which is exactly how a ``<lang>.tui.yaml`` pack writes it.
desktop: every key a ``<lang>.desktop.yaml`` pack can carry, in the three layers Desktop resolves:
         ``<key>`` (``apps/desktop/src/i18n/en.ts``), ``redesign.catalog.<key>`` (the redesigned shell's
         English wording, ``i18n/redesign/en.ts``) and ``redesign.<namespace>.<key>`` (the English of
         every redesign copy module in ``i18n/redesign-copy-keys.ts``). Only pure-template functions
         are kept, as ``{0}``/``{1}`` text (the rule ``scripts/export_desktop.mts`` writes by).
desktop_cases: every other Desktop function, by the same key, as a fingerprint of what it renders
         (``{"arity": n, "rows": [...]}``). A pack's ``<key>#<case>`` lines follow it: nothing is
         translated from it; it only tells the sync when the English under those lines changed.
web:     ``web/src/i18n/en.ts``, arrays left out.

The copy modules import the whole Desktop app, so the archive carries ``apps/desktop/src`` and
``apps/desktop/electron`` and every third-party package they import is replaced by an inert stub
(``_stub_packages``): evaluating the English needs no ``node_modules``. A module whose top level
needs a real package fails the extraction, and the sync refuses to run on it.
"""

from __future__ import annotations

import io
import json
import re
import shutil
import subprocess
import tarfile
import tempfile
from collections import defaultdict
from pathlib import Path

import yaml

TS_PATHS = ["ui-tui/src/i18n", "apps/shared", "apps/desktop/src", "apps/desktop/electron", "web/src/i18n/en.ts"]

_FLATTEN_TS = """
import { writeFileSync } from 'node:fs'
import { en } from './ui-tui/src/i18n/en.ts'
const out: Record<string, string> = {}
const walk = (o: any, p: string) => {
  for (const [k, v] of Object.entries(o)) {
    const key = p ? `${p}.${k}` : k
    if (typeof v === 'function') out[key] = String((v as any)(...Array.from({ length: (v as any).length }, (_, i) => `{${i}}`)))
    else if (typeof v === 'string') out[key] = v
    else if (v && typeof v === 'object') walk(v, key)
  }
}
walk(en, '')
import { en as desktop } from './apps/desktop/src/i18n/en.ts'
import { enRedesign } from './apps/desktop/src/i18n/redesign/en.ts'
import { REDESIGN_COPY_MODULES } from './apps/desktop/src/i18n/redesign-copy-keys.ts'
import { en as web } from './web/src/i18n/en.ts'
const PROBES = [0, 1, 2, 5]
type Tree = Record<string, unknown>
const isTree = (v: unknown): v is Tree => typeof v === 'object' && v !== null && !Array.isArray(v)

function template(fn: (...a: unknown[]) => unknown): null | string {
  const arity = Math.max(fn.length, 1)
  try {
    const text = fn(...Array.from({ length: arity }, (_, i) => `{${i}}`))
    if (typeof text !== 'string' || text.includes('undefined') || text.includes('NaN')) return null
    for (const n of PROBES) {
      const probed = fn(...Array.from({ length: arity }, () => n))
      let expected = text
      for (let i = 0; i < arity; i++) expected = expected.split(`{${i}}`).join(String(n))
      if (probed !== expected) return null
    }
    return text
  } catch {
    return null
  }
}

// What a function that is no template renders, one argument at a time: the fingerprint a pack's
// `<key>#<case>` lines follow. It changes exactly when the English wording or its conditions do.
const SIGNATURE_PROBES = [0, 1, 2, 3, 5, 11, 21, 22, 101, 1001, '', 'Ab Cd', null, undefined, true, false]
function signature(fn: (...a: unknown[]) => unknown): string {
  const arity = Math.max(fn.length, 1)
  const rows: unknown[] = []
  function record(args: unknown[]) {
    let out: unknown
    try { out = fn(...args) } catch { out = 'throws' }
    rows.push(typeof out === 'string' ? out : typeof out)
  }
  for (let i = 0; i < arity; i++) {
    for (const probe of SIGNATURE_PROBES) {
      const args = Array.from({ length: arity }, (_, j) => (j === i ? probe : `{${j}}`))
      record(args)
      // Some count messages change wording only when another argument is absent.
      if (typeof probe !== 'number') continue
      for (let j = 0; j < arity; j++) {
        if (j === i) continue
        for (const missing of [null, undefined]) record(args.map((a, k) => k === j ? missing : a))
      }
    }
  }
  return JSON.stringify({ arity, rows })
}

const cases: Record<string, string> = {}
function flat(tree: unknown, prefix = '', out: Record<string, string> = {}): Record<string, string> {
  if (Array.isArray(tree)) tree.forEach((v, i) => flat(v, `${prefix}${i}.`, out))
  else if (isTree(tree)) for (const [k, v] of Object.entries(tree)) flat(v, `${prefix}${k}.`, out)
  else {
    const text = typeof tree === 'string' ? tree : typeof tree === 'function' ? template(tree as never) : null
    if (text !== null) out[prefix.slice(0, -1)] = text
    else if (typeof tree === 'function') cases[prefix.slice(0, -1)] = signature(tree as never)
  }
  return out
}

const eligible = flat(desktop)
flat(enRedesign, 'redesign.catalog.', eligible)
for (const mod of REDESIGN_COPY_MODULES) flat(mod.english, `redesign.${mod.namespace}.`, eligible)
const desktopCases = { ...cases }
writeFileSync('english.json', JSON.stringify({desktop: eligible, desktop_cases: desktopCases, web: flat(JSON.parse(JSON.stringify(web, (_, v) => Array.isArray(v) ? undefined : v))), tui: out}))
"""

# `import x, { a, b as c } from 'pkg'`, `export { a } from 'pkg'`, `import 'pkg'`, `import('pkg')`.
_IMPORT = re.compile(r"""(?:import|export)\s+(type\s+)?([\w*${},\s]*?)\s*from\s*['"]([^'"]+)['"]|import\s*\(?\s*['"]([^'"]+)['"]""")
_LOCAL = re.compile(r"^(@/|@hermes/)")
_PACKAGE = re.compile(r"(@[\w.-]+/)?[\w-][\w.-]*(/[\w.-]+)*")
_JSX = {"jsx", "jsxs", "jsxDEV", "Fragment"}
# Callable, constructible, and every property is itself: enough for a module top level to run.
_STUB = """const handler = { get: (t, k) => (k === Symbol.toPrimitive ? () => '' : k === 'then' ? undefined : stub), apply: () => stub, construct: () => stub }
const stub = new Proxy(function () {}, handler)
export default stub
"""


def _stub_packages(root: Path) -> None:
    """Write an ESM stub under ``node_modules`` for every third-party module ``apps/`` imports, exporting
    each name some file imports from it."""
    names: dict[str, set[str]] = defaultdict(set)
    for path in (root / "apps").rglob("*"):
        if path.suffix not in (".ts", ".tsx", ".mts") or not path.is_file():
            continue
        for type_only, clause, spec, bare in _IMPORT.findall(path.read_text(encoding="utf-8")):
            spec = (spec or bare).split("?")[0]
            if _LOCAL.match(spec) or not _PACKAGE.fullmatch(spec):
                continue  # app code, a relative path, node:/bun: built-ins, or a string that only looks like an import
            exported = names[spec]
            braces = re.search(r"\{([^}]*)\}", clause or "")
            for part in (braces.group(1).split(",") if braces and not type_only else []):
                name = re.split(r"\s+as\s+", part.strip())[0]
                if re.fullmatch(r"[A-Za-z_$][\w$]*", name) and name != "default":
                    exported.add(name)
    names["react/jsx-runtime"] |= _JSX
    names["react/jsx-dev-runtime"] |= _JSX
    for spec, exported in names.items():
        parts = spec.split("/")
        package = "/".join(parts[:2] if spec.startswith("@") else parts[:1])
        sub = spec[len(package) + 1:]
        folder = root / "node_modules" / package
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "package.json").write_text(json.dumps({"name": package, "type": "module", "main": "index.js"}))
        target = folder / (sub if re.search(r"\.\w+$", sub) else f"{sub}.js") if sub else folder / "index.js"
        target.parent.mkdir(parents=True, exist_ok=True)
        assets = (".css", ".svg", ".png", ".woff", ".woff2")
        target.write_text("" if target.suffix in assets else _STUB + "".join(f"export const {n} = stub\n" for n in sorted(exported)))


def flatten(node, prefix: str = "") -> dict[str, str]:
    out: dict[str, str] = {}
    for key, value in (node or {}).items():
        path = f"{prefix}.{key}" if prefix else str(key)
        if isinstance(value, dict):
            out.update(flatten(value, path))
        else:
            out[path] = value
    return out


def _git(core: Path, *args: str) -> bytes:
    return subprocess.run(["git", "-C", str(core), *args], check=True, capture_output=True).stdout


def resolve(core: Path, ref: str) -> str:
    return _git(core, "rev-parse", ref).decode().strip()


def english(core: Path, sha: str) -> dict[str, dict[str, str]]:
    core_en = flatten(yaml.safe_load(_git(core, "show", f"{sha}:locales/en.yaml")))
    with tempfile.TemporaryDirectory(prefix="i18n-en-") as tmp:
        root = Path(tmp)
        archive = _git(core, "archive", sha, *TS_PATHS)
        with tarfile.open(fileobj=io.BytesIO(archive)) as tar:
            tar.extractall(root, filter="data")
        _stub_packages(root)
        (root / "node_modules" / "@hermes").mkdir(parents=True, exist_ok=True)
        (root / "node_modules" / "@hermes" / "shared").symlink_to(root / "apps" / "shared")
        (root / "tsconfig.json").write_text(json.dumps({"compilerOptions": {"paths": {"@/*": ["./apps/desktop/src/*"]}}}))
        (root / "flatten.ts").write_text(_FLATTEN_TS)
        bun = shutil.which("bun") or "bun"
        result = subprocess.run([bun, "--no-install", "flatten.ts"], env={"PATH": str(Path(bun).parent), "HOME": tmp}, cwd=root, capture_output=True, text=True)
        if result.returncode:
            raise RuntimeError(f"TS English extraction failed at {sha[:10]}: {result.stderr[-800:]}")
        catalogs = json.loads((root / "english.json").read_text(encoding="utf-8"))
    # An empty `desktop_cases` would read as "every Desktop function is gone" and drop every case line.
    if not all(catalogs[key] for key in ("tui", "desktop", "desktop_cases", "web")) or not core_en:
        raise ValueError("Empty English catalog; refusing sync")
    return {"core": core_en, **catalogs}
