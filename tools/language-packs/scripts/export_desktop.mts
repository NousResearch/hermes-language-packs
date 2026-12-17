/**
 * Export Desktop locale packs (`<lang>.desktop.yaml`) from hermes-agent's Desktop TS sources.
 *
 * Run from `<core>/apps/desktop` so its tsconfig path aliases and node_modules resolve:
 *
 *   cd <core>/apps/desktop && npx tsx <pack>/tools/language-packs/scripts/export_desktop.mts \
 *     --core <core> --out <dir> [--langs de fr ...]
 *
 * Desktop compiles only English in; each former bundled language keeps its sources on disk as this
 * exporter's input: `src/i18n/<lang>.ts` (export `<camelLang>`), `src/i18n/redesign/<lang>.ts`
 * (export `<camelLang>Redesign`) and the `<lang>` dictionary of every redesign copy module. A core
 * that still bundles the language (`TRANSLATIONS[lang]`, `REDESIGN_OVERLAYS[lang]`) is read the
 * same way. Output is a flat `"dotted.key": "text"` map of strings (JSON-quoted, valid YAML), in
 * three layers that mirror how Desktop resolves a pack (`registry.ts`, `redesign-copy.ts`):
 *
 *  - `<key>`: the classic catalog, in both shells. Only text that differs from English is written;
 *  - `redesign.catalog.<key>`: this language's redesign wording, layered over `<key>` in the
 *    redesigned shell only. Written where it differs from what renders below it there: this pack's
 *    `<key>`, else the English redesign wording, else English;
 *  - `redesign.<namespace>.<key>`: the redesign copy modules (`redesign-copy-keys.ts`), where the
 *    language's dictionary differs from English.
 *
 * A function leaf is written as a positional `{0}`/`{1}` template only when it is a pure template:
 * probing with numbers (0, 1, 2, 5) must give the same text as the `{i}` render. Other functions
 * are skipped and render English, counted as `dynamicSkipped` and by reason: `plural` (the text
 * depends on the value: plural forms, conditionals), `typed` (needs arguments of its own type:
 * `.toLowerCase()`, a lookup by an id) and `structured` (returns an object or list, which no pack
 * can carry; each one is named on stderr). Copy that wraps an element in words belongs in a
 * data-only `SlotTemplate` string (`sidebar.projects.branchOffBase: 'branch off {0}'`), which
 * exports like any string. A language
 * with no Desktop sources gets an empty map. `scripts/regenerate_desktop.py` merges the output into
 * the pack; this script only writes `<dir>/<lang>.desktop.yaml` and prints per-language counts.
 */

import { execFileSync } from 'node:child_process'
import { existsSync, mkdirSync, readdirSync, writeFileSync } from 'node:fs'
import { register } from 'node:module'
import { join, resolve } from 'node:path'
import { pathToFileURL } from 'node:url'

const LANGS = ['de', 'fr', 'es', 'it', 'pt', 'ru', 'uk', 'tr', 'hu', 'ga', 'af', 'ar', 'ja', 'ko', 'zh', 'zh-hant']
const PROBES = [0, 1, 2, 5]

type Tree = Record<string, unknown>
const isTree = (v: unknown): v is Tree => typeof v === 'object' && v !== null && !Array.isArray(v)

function arg(name: string): string | undefined {
  const i = process.argv.indexOf(name)
  return i >= 0 ? process.argv[i + 1] : undefined
}

function argList(name: string): string[] | undefined {
  const i = process.argv.indexOf(name)
  if (i < 0) return undefined
  const out: string[] = []
  for (const v of process.argv.slice(i + 1)) {
    if (v.startsWith('--')) break
    out.push(v)
  }
  return out
}

type Skip = 'plural' | 'structured' | 'typed'
type Rendered = { skip: Skip } | { text: string }

/** An object or list is copy no pack can carry; any other value (`cwd => cwd` echoing a number
 *  probe) only needs its own argument type. */
const notText = (value: unknown): Skip => (typeof value === 'object' && value !== null ? 'structured' : 'typed')

/** `{i}` template for a pure-template function, else why it is not one. */
function template(fn: (...a: unknown[]) => unknown): Rendered {
  const arity = Math.max(fn.length, 1)
  const args = (fill: (i: number) => unknown) => Array.from({ length: arity }, (_, i) => fill(i))
  try {
    const text = fn(...args(i => `{${i}}`))
    if (typeof text !== 'string') return { skip: notText(text) }
    if (text.includes('undefined') || text.includes('NaN')) return { skip: 'typed' }
    for (const n of PROBES) {
      const probed = fn(...args(() => n))
      if (typeof probed !== 'string') return { skip: notText(probed) }
      let expected = text
      for (let i = 0; i < arity; i++) expected = expected.split(`{${i}}`).join(String(n))
      if (probed !== expected) return { skip: 'plural' }
    }
    return { text }
  } catch {
    return { skip: 'typed' }
  }
}

function leaves(tree: unknown, prefix = '', out = new Map<string, unknown>()): Map<string, unknown> {
  if (Array.isArray(tree)) {
    tree.forEach((v, i) => leaves(v, `${prefix}${i}.`, out))
  } else if (isTree(tree)) {
    for (const [k, v] of Object.entries(tree)) leaves(v, `${prefix}${k}.`, out)
  } else if (prefix) {
    out.set(prefix.slice(0, -1), tree)
  }
  return out
}

function render(value: unknown): Rendered {
  if (typeof value === 'string') return { text: value }
  if (typeof value === 'function') return template(value as (...a: unknown[]) => unknown)
  return { skip: 'structured' }
}

function asText(value: unknown): null | string {
  const rendered = render(value)
  return 'text' in rendered ? rendered.text : null
}

// Catalog modules import components that import stylesheets/assets; load those as empty modules.
const ASSET_LOADER = `export async function load(url, context, next) {
  if (/\\.(css|svg|png|jpe?g|gif|webp|woff2?|mp3|wav)(\\?.*)?$/.test(url)) {
    return { format: 'module', source: 'export default ""', shortCircuit: true }
  }
  return next(url, context)
}`
register(`data:text/javascript,${encodeURIComponent(ASSET_LOADER)}`)

const core = resolve(arg('--core') ?? '.')
const outDir = resolve(arg('--out') ?? '.')
const langs = argList('--langs') ?? LANGS
const git = (...args: string[]) => execFileSync('git', ['-C', core, ...args], { encoding: 'utf8' }).trim()
if (git('status', '--porcelain', '--', 'apps/desktop', 'apps/shared')) throw Error('Export requires a clean Desktop checkout')
if (existsSync(outDir) && readdirSync(outDir).length) throw Error('Use an empty export directory')
const revision = git('rev-parse', 'HEAD')
const i18n = join(core, 'apps/desktop/src/i18n')
const load = (p: string) => import(pathToFileURL(join(i18n, p)).href)
const camel = (lang: string) => lang.replace(/-(\w)/g, (_, c: string) => c.toUpperCase())

/** Export `name` of `src/i18n/<path>`, or undefined when the file is gone. */
async function source(path: string, name: string): Promise<unknown> {
  return existsSync(join(i18n, path)) ? (await load(path))[name] : undefined
}

const { TRANSLATIONS } = await load('catalog.ts')
const { REDESIGN_OVERLAYS } = await load('redesign/index.ts')
const { enRedesign } = await load('redesign/en.ts')
const { REDESIGN_COPY_MODULES } = await load('redesign-copy-keys.ts')
const english = leaves(TRANSLATIONS.en)
const englishRedesign = leaves(enRedesign)

mkdirSync(outDir, { recursive: true })
const report: Record<string, Record<string, number>> = {}
const structured: string[] = []

for (const lang of langs) {
  const catalog = lang === 'en' ? undefined : (TRANSLATIONS[lang] ?? (await source(`${lang}.ts`, camel(lang))))
  const overlay = catalog && (REDESIGN_OVERLAYS[lang] ?? (await source(`redesign/${lang}.ts`, `${camel(lang)}Redesign`)))
  const pack = new Map<string, string>()
  const stats = { classic: 0, redesignCatalog: 0, redesignCopy: 0, sameAsEnglish: 0, dynamicSkipped: 0, plural: 0, typed: 0, structured: 0 }
  const skip = (key: string, value: unknown) => {
    const rendered = render(value)
    if (!('skip' in rendered)) return
    stats.dynamicSkipped++
    stats[rendered.skip]++
    if (rendered.skip === 'structured') structured.push(`${lang}:${key}`)
  }

  for (const [key, value] of catalog ? leaves(catalog) : []) {
    const en = english.get(key)
    if (en === undefined) continue
    const text = asText(value)
    if (text === null) { if (value !== en) skip(key, value); continue }
    if (value === en || text === asText(en)) { stats.sameAsEnglish++; continue }
    pack.set(key, text)
    stats.classic++
  }

  for (const [key, value] of overlay ? leaves(overlay) : []) {
    const en = english.get(key)
    if (en === undefined) continue
    const text = asText(value)
    if (text === null) { skip(`redesign.catalog.${key}`, value); continue }
    if (text === (pack.get(key) ?? asText(englishRedesign.get(key) ?? en))) continue
    pack.set(`redesign.catalog.${key}`, text)
    stats.redesignCatalog++
  }

  // A copy module resolves its own dictionary only for a bundled locale: mark this language bundled
  // in this process so `mod(lang)` returns that dictionary instead of English.
  if (catalog && !Object.hasOwn(TRANSLATIONS, lang)) TRANSLATIONS[lang] = catalog
  for (const mod of catalog ? REDESIGN_COPY_MODULES : []) {
    const en = leaves(mod.english)
    for (const [key, value] of leaves(mod(lang))) {
      const base = en.get(key)
      if (base === undefined) continue
      const text = asText(value)
      if (text === null) { if (value !== base) skip(`redesign.${mod.namespace}.${key}`, value); continue }
      if (value === base || text === asText(base)) continue
      pack.set(`redesign.${mod.namespace}.${key}`, text)
      stats.redesignCopy++
    }
  }

  const lines = [...pack.keys()].sort().map(key => `${JSON.stringify(key)}: ${JSON.stringify(pack.get(key))}`)
  writeFileSync(join(outDir, `${lang}.desktop.yaml`), lines.length ? lines.join('\n') + '\n' : '{}\n')
  report[lang] = stats
}

writeFileSync(join(outDir, 'revision'), revision + '\n')
if (structured.length) console.error(`Not text, left in English: ${structured.join(', ')}`)
console.log(JSON.stringify(report, null, 1))
