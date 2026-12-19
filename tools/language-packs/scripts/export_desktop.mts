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
 * A function leaf is written as a positional `{0}`/`{1}` template when it is a pure template:
 * probing with numbers (0, 1, 2, 5) gives the `{i}` render, and so does every call of the typed
 * probe grid (`desktop_cases.mts`). Over an English function with conditions that template is the
 * function's only case, `<key>#*`. A function whose text depends on its arguments (plural forms,
 * optional parts) is written as `<key>#<case>` lines (`messageFromCases` in the core runtime),
 * counted as `functionCases`/`caseLines`, when the core runtime renders them exactly as the
 * function on every probe call. A core without that runtime gets none (`noRuntime`). The rest is
 * skipped and renders English, counted as `dynamicSkipped`, by reason, and listed in
 * `<dir>/unsupported.json`: `typed` (an argument the copy transforms, a list), `condition`
 * (number formatting, unbounded conditions), `grid` (too many arguments to probe) and
 * `structured` (returns an object or list, which no pack can carry; named on stderr). Then each
 * language's pack is registered with Desktop's registry and every function the former language
 * translates is compared in both shells (`parityClassic`, `parityRedesign`); an exported line that
 * renders differently fails the run. Copy that wraps an element in words belongs in a data-only
 * `SlotTemplate` string (`sidebar.projects.branchOffBase: 'branch off {0}'`), which exports like
 * any string. A language
 * with no Desktop sources gets an empty map. `scripts/regenerate_desktop.py` merges the output into
 * the pack; this script only writes `<dir>/<lang>.desktop.yaml` and prints per-language counts.
 */

import { execFileSync } from 'node:child_process'
import { existsSync, mkdirSync, readdirSync, writeFileSync } from 'node:fs'
import { createRequire, register } from 'node:module'
import { join, resolve } from 'node:path'
import { pathToFileURL } from 'node:url'

import { differences, parameterKinds, probeGrid, type Reason, type Runtime, synthesize } from './desktop_cases.mts'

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

type Fn = (...a: unknown[]) => unknown

function skipReason(value: unknown): Skip {
  const rendered = render(value)
  return 'skip' in rendered ? rendered.skip : 'structured'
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
const registry = await load('registry.ts')
const shared = await import(pathToFileURL(join(core, 'apps/shared/src/i18n.ts')).href)
const english = leaves(TRANSLATIONS.en)
const englishRedesign = leaves(enRedesign)
// A core whose runtime predates `<key>#<case>` lines gets none: its clients would ignore them.
const runtime: Runtime | undefined = shared.messageFromCases
const ts = createRequire(join(core, 'apps/desktop/package.json'))('typescript')
const params = parameterKinds(ts, join(core, 'apps/desktop'))

mkdirSync(outDir, { recursive: true })
const report: Record<string, Record<string, number>> = {}
const structured: string[] = []
const unsupported: Record<string, Record<string, string[]>> = {}
const broken: string[] = []

for (const lang of langs) {
  const catalog = lang === 'en' ? undefined : (TRANSLATIONS[lang] ?? (await source(`${lang}.ts`, camel(lang))))
  const overlay = catalog && (REDESIGN_OVERLAYS[lang] ?? (await source(`redesign/${lang}.ts`, `${camel(lang)}Redesign`)))
  const pack = new Map<string, string>()
  const stats = {
    classic: 0, redesignCatalog: 0, redesignCopy: 0, sameAsEnglish: 0, functionCases: 0, caseLines: 0,
    verifiedTemplates: 0, disprovedTemplates: 0, fractionalDiffers: 0, dynamicSkipped: 0, plural: 0, typed: 0, structured: 0,
    condition: 0, grid: 0, noRuntime: 0
  }
  const skip = (key: string, reason: Reason | Skip | 'noRuntime') => {
    stats.dynamicSkipped++
    stats[reason]++
    ;((unsupported[lang] ??= {})[reason] ??= []).push(key)
    if (reason === 'structured') structured.push(`${lang}:${key}`)
  }
  /** `asText`, except a function the number probes took for a template but the typed probe grid
   *  disproves (`code => code === null ? 'Pending' : \`Exit code: ${code}\``): null, so it takes
   *  the function path. */
  const proven = (path: string, value: unknown): null | string => {
    const text = asText(value)
    const kinds = params.get(path)
    const grid = typeof value === 'function' && text !== null && kinds ? probeGrid(kinds) : null
    if (!grid || !differences(value as Fn, (...a: unknown[]) => shared.formatPositional(text, a), grid)) return text
    stats.disprovedTemplates++
    return null
  }
  /** Write a function that is no pure template as cases, or as a template the probe grid proves. */
  const exportFunction = (key: string, path: string, value: Fn, below: unknown): boolean => {
    const kinds = params.get(path)
    if (!runtime) { skip(key, 'noRuntime'); return false }
    if (!kinds) { skip(key, 'typed'); return false }
    const grid = probeGrid(kinds)
    if (grid && typeof below === 'function' && !differences(value, below as Fn, grid)) { stats.sameAsEnglish++; return false }
    const fit = synthesize(value, english.get(path) as Fn, kinds, lang, runtime, shared.formatPositional)
    if ('reason' in fit) { skip(key, fit.reason); return false }
    if (fit.fractionalDiffers) stats.fractionalDiffers++
    const entries = Object.entries(fit.cases)
    if (entries.length === 1 && asText(english.get(path)) !== null) {
      // One default case over English that is itself a template: a positional template, proven on
      // the probe grid, that any client renders. Over an English function the sync could not track
      // a template line, so it stays a `#*` case.
      pack.set(key, entries[0][1])
      stats.verifiedTemplates++
      return true
    }
    for (const [name, template] of entries) pack.set(`${key}#${name}`, template)
    stats.functionCases++
    stats.caseLines += entries.length
    return true
  }

  const ownLeaves = catalog ? leaves(catalog) : new Map<string, unknown>()
  /** A template over English that is a function with conditions (a German `{0} Aufträge` over
   *  English `1 job`/`{0} jobs`) is that function's only case: the sync tracks it by the
   *  function's English, and a client without case support keeps the English forms. */
  const setTemplate = (id: string, path: string, text: string): boolean => {
    if (runtime && asText(english.get(path)) === null) {
      pack.set(`${id}#*`, text)
      stats.functionCases++
      stats.caseLines++
      return false
    }
    pack.set(id, text)
    return true
  }
  /** This pack's classic wording of `key` when it is one template for every call. */
  const classicTemplate = (key: string) => {
    const lines = [...pack.keys()].filter(k => k.startsWith(`${key}#`))
    return pack.get(key) ?? (lines.length === 1 && lines[0] === `${key}#*` ? pack.get(lines[0]) : undefined)
  }

  for (const [key, value] of ownLeaves) {
    const en = english.get(key)
    if (en === undefined) continue
    const text = proven(key, value)
    if (text === null) {
      if (value === en) continue
      if (typeof value === 'function') exportFunction(key, key, value as Fn, en)
      else skip(key, skipReason(value))
      continue
    }
    if (value === en || text === asText(en)) { stats.sameAsEnglish++; continue }
    if (setTemplate(key, key, text)) stats.classic++
  }

  for (const [key, value] of overlay ? leaves(overlay) : []) {
    const en = english.get(key)
    if (en === undefined) continue
    const text = proven(key, value)
    const id = `redesign.catalog.${key}`
    if (text === null) {
      // What the redesigned shell renders under this key without the line: this language's own
      // wording when it has one, else the English redesign wording.
      const own = ownLeaves.get(key)
      const below = own !== undefined && own !== en ? own : (englishRedesign.get(key) ?? en)
      if (typeof value === 'function' && exportFunction(id, key, value as Fn, below)) stats.redesignCatalog++
      else if (typeof value !== 'function') skip(id, 'structured')
      continue
    }
    if (text === (classicTemplate(key) ?? asText(englishRedesign.get(key) ?? en))) continue
    if (setTemplate(id, key, text)) stats.redesignCatalog++
  }

  if (catalog && runtime) broken.push(...parity(lang, catalog, overlay, pack, stats))

  // A copy module resolves its own dictionary only for a bundled locale: mark this language bundled
  // in this process so `mod(lang)` returns that dictionary instead of English.
  if (catalog && !Object.hasOwn(TRANSLATIONS, lang)) TRANSLATIONS[lang] = catalog
  for (const mod of catalog ? REDESIGN_COPY_MODULES : []) {
    const en = leaves(mod.english)
    for (const [key, value] of leaves(mod(lang))) {
      const base = en.get(key)
      if (base === undefined) continue
      const text = asText(value)
      if (text === null) { if (value !== base) skip(`redesign.${mod.namespace}.${key}`, skipReason(value)); continue }
      if (value === base || text === asText(base)) continue
      pack.set(`redesign.${mod.namespace}.${key}`, text)
      stats.redesignCopy++
    }
  }

  const lines = [...pack.keys()].sort().map(key => `${JSON.stringify(key)}: ${JSON.stringify(pack.get(key))}`)
  writeFileSync(join(outDir, `${lang}.desktop.yaml`), lines.length ? lines.join('\n') + '\n' : '{}\n')
  report[lang] = stats
}

/**
 * Render every function the former catalog translates through Desktop's own registry with this
 * pack, in both shells, and compare with the former language on the probe grid. The pack is
 * registered under a private-use id (`de-x-parity`: same plural rules) so no bundled catalog of the
 * language can stand in for it. Returns exported keys that render differently: an exporter bug.
 */
function parity(lang: string, catalog: unknown, overlay: unknown, pack: Map<string, string>, stats: Record<string, number>): string[] {
  const id = `${lang}-x-parity`
  registry.registerAppLocale(id, { translations: Object.fromEntries(pack) }, 'backend')
  const classic = leaves(registry.resolveTranslations(id, 'classic'))
  const redesign = leaves(registry.resolveTranslations(id, 'redesign'))
  const own = leaves(catalog)
  const reworded = overlay ? leaves(overlay) : new Map<string, unknown>()
  const lines = new Set([...pack.keys()].map(k => k.split('#')[0]))
  const exported = (key: string) => lines.has(key)
  const bad: string[] = []
  const counts = { functionsTranslated: 0, parityClassic: 0, parityRedesign: 0, parityUnprobed: 0 }
  for (const [key, en] of english) {
    if (typeof en !== 'function') continue
    const value = own.get(key)
    if (value === en && !reworded.has(key)) continue
    const kinds = params.get(key)
    const grid = kinds && probeGrid(kinds)
    counts.functionsTranslated++
    if (!grid) { counts.parityUnprobed++; continue }
    const legacyRedesign = reworded.get(key) ?? (value === en ? (englishRedesign.get(key) ?? en) : value)
    const pairs = [
      ['classic', value, classic.get(key), key],
      ['redesign', legacyRedesign, redesign.get(key), `redesign.catalog.${key}`]
    ] as const
    for (const [shell, legacy, now, line] of pairs) {
      if (typeof legacy !== 'function' || typeof now !== 'function') continue
      if (!differences(legacy as Fn, now as Fn, grid)) counts[shell === 'classic' ? 'parityClassic' : 'parityRedesign']++
      else if (exported(line) || (shell === 'redesign' && !reworded.has(key) && exported(key))) bad.push(`${lang}:${shell}:${key}`)
    }
  }
  registry.unregisterAppLocaleSource('backend')
  Object.assign(stats, counts)
  return bad
}

writeFileSync(join(outDir, 'revision'), revision + '\n')
writeFileSync(join(outDir, 'unsupported.json'), JSON.stringify(unsupported, null, 1) + '\n')
if (structured.length) console.error(`Not text, left in English: ${structured.join(', ')}`)
console.log(JSON.stringify(report, null, 1))
if (broken.length) {
  console.error(`Exported but rendering differently from the former catalog: ${broken.join(', ')}`)
  process.exit(1)
}
