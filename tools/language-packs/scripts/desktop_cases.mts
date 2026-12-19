/**
 * Turn a former bundled Desktop function message into data a pack can carry: `<key>#<case>` lines
 * (`apps/shared/src/i18n.ts` `messageFromCases`, Desktop's runtime). Used by `export_desktop.mts`.
 *
 * A case's conditions read one call argument each: `i=n` (that number), `i:<category>` (a CLDR
 * plural category of the pack's language, `Intl.PluralRules`) or `i:none` (undefined, null, `''`,
 * `false`); `*` is the default. The function's parameter types (the `Translations` interface, read
 * with the TypeScript checker) give each argument's probe values. Synthesis:
 *
 *  1. every argument value falls in a class: `none`, a non-empty value (`some`), a plural category
 *     or, once split out, an exact number;
 *  2. each combination of classes takes the template its representative call renders (a text
 *     argument is passed as `{i}`, a counted number is replaced by `{i}`);
 *  3. a number whose call disagrees with its category's template is split out as an exact case,
 *     a bounded number of times;
 *  4. cases equal to the most common template collapse into `*`, and conditions that change no
 *     render are dropped.
 *
 * Every step is checked by rendering the cases through the core runtime (`messageFromCases`) over
 * the whole probe grid, with real text (`Ab Cd`) rather than placeholders, and comparing with the
 * former function: a function is exported only when every probe renders identically. Fractional
 * numbers are not probed (call sites pass counts); `fractionalDiffers` reports where they would
 * differ. The former function is the core repository's own TypeScript, run in this process; pack
 * data is never evaluated.
 */

type Fn = (...args: unknown[]) => unknown
type Message = (...args: unknown[]) => string
export type Kind = 'bool' | 'null' | 'number' | 'other' | 'text' | 'undefined'
export type Reason = 'condition' | 'grid' | 'structured' | 'typed'
export type Runtime = (cases: Record<string, string>, locale: string, below: Message) => Message
export type Synthesis = { cases: Record<string, string>; fractionalDiffers: boolean } | { reason: Reason }

const NUMBERS = [
  0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15, 16, 17, 18, 19, 20, 21, 22, 23, 24, 25, 100, 101, 102, 103,
  105, 111, 112, 1000, 1001, 1002, 1005
]
const FEW_NUMBERS = [0, 1, 2, 3, 4, 5, 11, 12, 21, 22, 25, 101, 102, 105, 111, 1001]
const FRACTIONS = [0.5, 1.5, 2.5]
const TEXTS = ['Ab Cd', '']
const GRID_LIMIT = 5_000
const MAX_EXACT = 6

const isNone = (v: unknown) => v === undefined || v === null || v === '' || v === false

function values(kinds: ReadonlySet<Kind>, numbers: number[]): unknown[] {
  const out: unknown[] = []
  if (kinds.has('number')) out.push(...numbers)
  if (kinds.has('text')) out.push(...TEXTS)
  if (kinds.has('bool')) out.push(true, false)
  if (kinds.has('null')) out.push(null)
  if (kinds.has('undefined')) out.push(undefined)
  return out
}

function product(domains: unknown[][]): unknown[][] {
  return domains.reduce<unknown[][]>((acc, domain) => acc.flatMap(p => domain.map(v => [...p, v])), [[]])
}

function call(fn: Fn, args: unknown[]): unknown {
  try {
    return fn(...args)
  } catch {
    return undefined
  }
}

/** Every probe call of a function with these parameters, or null when the types have no probe
 *  values (an object or list argument) or too many combinations. */
export function probeGrid(params: ReadonlySet<Kind>[], numbers: number[] = NUMBERS): null | unknown[][] {
  if (!params.length || params.some(kinds => kinds.has('other') || !kinds.size)) return null
  const grid = product(params.map(kinds => values(kinds, numbers)))
  if (grid.length <= GRID_LIMIT) return grid
  return numbers === FEW_NUMBERS ? null : probeGrid(params, FEW_NUMBERS)
}

/** Probe calls where two messages render differently (thrown errors count as `undefined`). */
export function differences(a: Fn, b: Fn, grid: unknown[][]): number {
  return grid.filter(p => call(a, p) !== call(b, p)).length
}

interface Fit {
  exact: Set<number>[]
  rules: Intl.PluralRules
}

function classOf(fit: Fit, arg: number, value: unknown): string {
  if (isNone(value)) return 'none'
  if (typeof value === 'number') return fit.exact[arg].has(value) ? `=${value}` : `:${fit.rules.select(value)}`
  return 'some'
}

/** The template one combination of classes renders, from a representative call: a text argument
 *  is passed as `{i}`; a number in a plural category takes the largest member (a different one per
 *  argument) and is replaced by `{i}` in the output; an exact number, or the only member of its
 *  category, stays literal (`1 Datei`). */
function cellTemplate(fn: Fn, cell: string[], members: unknown[][]): null | string {
  const used = new Set<number>()
  const rep = cell.map((c, i) => {
    const seen = [...new Set(members.map(p => p[i]))]
    if (c === 'some') return seen.find(v => typeof v === 'string') !== undefined ? `{${i}}` : seen[0]
    if (!c.startsWith(':')) return seen[0]
    const pick = (seen as number[]).sort((a, b) => b - a).find(v => !used.has(v)) ?? (seen[0] as number)
    used.add(pick)
    return pick
  })
  const out = call(fn, rep)
  if (typeof out !== 'string') return null
  // Longest number first, and only where it stands alone, so `1` never matches inside `1005`.
  let template = out
  // A category with one probe member (`one` is only 1 in German) reads best literal, like an exact.
  const counted = cell.flatMap((c, i) => (c.startsWith(':') && new Set(members.map(p => p[i])).size > 1 ? [i] : []))
  for (const i of counted.sort((a, b) => String(rep[b]).length - String(rep[a]).length)) {
    const digits = String(rep[i]).replace('.', '\\.')
    template = template.replace(new RegExp(`(?<![\\d.])${digits}(?![\\d]|\\.\\d)`, 'g'), `{${i}}`)
  }
  return template
}

/** Probe call indices by their combination of classes. */
function cellsOf(fit: Fit, grid: unknown[][]): Map<string, number[]> {
  const cells = new Map<string, number[]>()
  grid.forEach((p, n) => {
    const key = p.map((v, i) => classOf(fit, i, v)).join('|')
    const members = cells.get(key)
    if (members) members.push(n)
    else cells.set(key, [n])
  })
  return cells
}

function caseKey(cell: string): string {
  const atoms = cell
    .split('|')
    .flatMap((c, i) => (c === 'some' ? [] : c === 'none' ? [`${i}:none`] : [`${i}${c}`]))
  return atoms.length ? atoms.join('&') : '*'
}

export function synthesize(
  fn: Fn,
  english: Fn,
  params: ReadonlySet<Kind>[],
  locale: string,
  runtime: Runtime,
  formatPositional: (template: string, args: readonly unknown[]) => string
): Synthesis {
  if (!params.length || params.some(kinds => kinds.has('other') || !kinds.size)) return { reason: 'typed' }
  const grid = probeGrid(params)
  if (!grid) return { reason: 'grid' }
  const expected = grid.map(p => call(fn, p))
  if (expected.some(v => typeof v !== 'string')) {
    return { reason: expected.some(v => typeof v === 'object' && v !== null) ? 'structured' : 'typed' }
  }

  const fit: Fit = { exact: params.map(() => new Set<number>()), rules: new Intl.PluralRules(locale) }
  let templates = new Map<string, string>()
  for (;;) {
    templates = new Map()
    // Larger cells first, and a cell reuses a template an earlier one found whenever it renders all
    // of its calls: one wording serves `1` and `5` where the language does not tell them apart.
    const known: string[] = []
    const fits = (template: string, members: number[]) =>
      members.every(n => formatPositional(template, grid[n]) === expected[n])
    const cells = [...cellsOf(fit, grid)].sort((a, b) => b[1].length - a[1].length)
    for (const [cell, members] of cells) {
      let template = known.find(t => fits(t, members))
      if (template === undefined) {
        const own = cellTemplate(fn, cell.split('|'), members.map(n => grid[n]))
        if (own === null) return { reason: 'typed' }
        known.push((template = own))
      }
      templates.set(cell, template)
    }
    const misses = new Map<string, number>()
    let broken = false
    for (const [cell, members] of cells) {
      for (const n of members) {
        if (formatPositional(templates.get(cell)!, grid[n]) === expected[n]) continue
        broken = true
        grid[n].forEach((v, i) => {
          if (typeof v === 'number' && !fit.exact[i].has(v)) misses.set(`${i}:${v}`, (misses.get(`${i}:${v}`) ?? 0) + 1)
        })
      }
    }
    if (!broken) break
    const worst = [...misses].sort((a, b) => b[1] - a[1])[0]
    if (!worst) return { reason: 'typed' } // a text argument the function transforms (`toLowerCase()`)
    const [arg, value] = worst[0].split(':').map(Number)
    fit.exact[arg].add(value)
    if (fit.exact[arg].size > MAX_EXACT) return { reason: 'condition' }
  }

  const renders = (cases: Record<string, string>) => {
    const message = runtime(cases, locale, english as Message)
    return grid.every((p, n) => call(message, p) === expected[n])
  }

  // Cases from cells. The default is the template of the cell with no condition (every argument
  // present and no counted number), else the most common one.
  const weight = new Map<string, number>()
  for (const [cell, members] of cellsOf(fit, grid)) {
    weight.set(templates.get(cell)!, (weight.get(templates.get(cell)!) ?? 0) + members.length)
  }
  const unconditioned = [...templates].find(([cell]) => caseKey(cell) === '*')
  const fallback = unconditioned ? unconditioned[1] : [...weight].sort((a, b) => b[1] - a[1])[0][0]
  let cases: Record<string, string> = { '*': fallback }
  for (const [cell, template] of templates) {
    const key = caseKey(cell)
    if (key !== '*') cases[key] = template
  }
  if (!renders(cases)) return { reason: 'condition' }

  // Until nothing changes: drop cases the rest already render (most specific first), then
  // conditions no render needs.
  const specificFirst = (a: string, b: string) => b.split('&').length - a.split('&').length || (a < b ? -1 : 1)
  for (let changed = true; changed; ) {
    changed = false
    for (const key of Object.keys(cases).filter(k => k !== '*').sort(specificFirst)) {
      const { [key]: _drop, ...rest } = cases
      if (renders(rest)) {
        cases = rest
        changed = true
      }
    }
    for (const key of Object.keys(cases).filter(k => k !== '*').sort(specificFirst)) {
      const atoms = key.split('&')
      for (const atom of atoms) {
        // A template that spells a number out (`1 Datei`) keeps the condition that picks it.
        const [, arg, numeric] = /^(\d+)(=|:(?!none))/.exec(atom) ?? []
        if (numeric && !cases[key].includes(`{${arg}}`)) continue
        const shorter = atoms.filter(a => a !== atom).join('&') || '*'
        if (shorter in cases && cases[shorter] !== cases[key]) continue
        const { [key]: template, ...rest } = cases
        const next = { ...rest, [shorter]: template }
        if (renders(next)) {
          cases = next
          changed = true
          break
        }
      }
    }
  }

  const message = runtime(cases, locale, english as Message)
  const fractional = product(params.map(kinds => values(kinds, kinds.has('number') ? FRACTIONS : [])).map(d => (d.length ? d : [undefined])))
  const fractionalDiffers = params.some(k => k.has('number')) && fractional.some(p => call(message, p) !== call(fn, p))
  return { cases: Object.fromEntries(Object.entries(cases).sort()), fractionalDiffers }
}

type TS = typeof import('typescript')

/** Parameter kinds of every function leaf of `Translations`, by dotted key. */
export function parameterKinds(ts: TS, desktop: string): Map<string, ReadonlySet<Kind>[]> {
  const config = ts.getParsedCommandLineOfConfigFile(`${desktop}/tsconfig.json`, {}, {
    ...ts.sys,
    onUnRecoverableConfigFileDiagnostic: () => {}
  })
  if (!config) throw Error('Cannot read the Desktop tsconfig')
  const file = `${desktop}/src/i18n/types.ts`
  const program = ts.createProgram([file], { ...config.options, noEmit: true })
  const checker = program.getTypeChecker()
  const source = program.getSourceFile(file)!
  let root: import('typescript').Type | undefined
  ts.forEachChild(source, node => {
    if (ts.isInterfaceDeclaration(node) && node.name.text === 'Translations') root = checker.getTypeAtLocation(node)
  })
  if (!root) throw Error('No Translations interface in src/i18n/types.ts')

  const kindsOf = (type: import('typescript').Type, optional: boolean): Set<Kind> => {
    const out = new Set<Kind>(optional ? ['undefined'] : [])
    for (const part of type.isUnion() ? type.types : [type]) {
      const f = part.flags
      if (f & ts.TypeFlags.NumberLike) out.add('number')
      else if (f & ts.TypeFlags.StringLike) out.add('text')
      else if (f & ts.TypeFlags.BooleanLike) out.add('bool')
      else if (f & ts.TypeFlags.Null) out.add('null')
      else if (f & (ts.TypeFlags.Undefined | ts.TypeFlags.Void)) out.add('undefined')
      else if (f & (ts.TypeFlags.Any | ts.TypeFlags.Unknown)) out.add('text')
      else out.add('other')
    }
    return out
  }

  const out = new Map<string, ReadonlySet<Kind>[]>()
  const seen = new Set<import('typescript').Type>()
  const walk = (type: import('typescript').Type, prefix: string) => {
    if (seen.has(type)) return
    seen.add(type)
    for (const prop of checker.getPropertiesOfType(type)) {
      const t = checker.getTypeOfSymbol(prop)
      const key = `${prefix}${prop.name}`
      // `string | ((provider, model) => string)`: a leaf a locale may write either way.
      const callable = t.isUnion() ? (t.types.find((m: import('typescript').Type) => m.getCallSignatures().length) ?? t) : t
      const [signature] = callable.getCallSignatures()
      if (signature) {
        out.set(
          key,
          signature.parameters.map(p => {
            const decl = p.valueDeclaration
            const optional = Boolean(decl && ts.isParameter(decl) && (decl.questionToken || decl.initializer))
            return kindsOf(checker.getTypeOfSymbol(p), optional)
          })
        )
      } else {
        const inner = checker.getNonNullableType(t)
        if (inner.flags & (ts.TypeFlags.Object | ts.TypeFlags.Intersection) && !checker.isArrayType(inner)) walk(inner, `${key}.`)
      }
    }
    seen.delete(type)
  }
  walk(root, '')
  return out
}
