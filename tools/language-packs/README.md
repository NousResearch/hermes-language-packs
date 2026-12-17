# Language-pack sync

The plugin lives at the repository root. These tools run in CI, not as plugin code.

The read-only workflow checks catalogs on Linux, macOS and Windows and previews English changes without model credentials. To enable paid sync, provision a dedicated spend-capped `I18N_LLM_API_KEY` secret and allow the repository's built-in `GITHUB_TOKEN` to push to `main`. Use `LANGUAGE_PACKS_SYNC=manual` for a maintainer-triggered run on main. Set `LANGUAGE_PACKS_SYNC=on` for recurring runs only after reviewing the preview and budget. Remove that variable to stop sync. Do not copy the core GitHub App credentials here.

## What runs, and when

`.github/workflows/language-packs-sync.yml`, three times a day (off until `LANGUAGE_PACKS_SYNC=on`):

1. PRs run only read-only tests and a credential-free preview. Scheduled and manual syncs on the current pack `main` resolve `hermes-agent/main` to an exact SHA and skip it if already checkpointed. Before inference, both heads must still match. Direct pushes to core `main` count too. Deferred backfill resumes at the next new head, not on every timer tick.
2. For every key that is **missing from a pack, or whose English changed in between**:
   1. a translation a person fixed against the current English is left alone;
   2. the same English already translated in that language is reused, with no model call;
   3. the translator model writes it, given `glossary/`, the old English and translation when the English was
      edited, and the German, French and Spanish versions as context;
   4. `scripts/checks.py` must pass: placeholders, `` `code` ``, slash commands, line breaks, indentation, length;
   5. a judge model from a different vendor must pass it;
   6. a refusal is retried with the reason (twice), then the key is left out and shows English until a later run.
3. English keys that no longer exist leave the packs; `plugin.yaml`'s patch version moves.
4. `hermes plugins validate` runs before the workflow pushes the changed catalogs to this repository. A concurrent change to `main` rejects the push; rerun from the new head.
5. Once the pack repository is public, hermes-agent's `language-packs-pin.yml` checks the manifest at an exact commit and proposes newer versions in one human-reviewed catalog PR. It uses core's protected GitHub App, not this repository's token.

Nothing in the packs needs a ledger: staleness follows from the English at `.source-sha`, and
`state/<lang>.json` holds only the keys a person fixed.

## Desktop keys

A `<lang>.desktop.yaml` pack has three layers, all machine-translatable from English:

| Key | Shell | English source |
| --- | --- | --- |
| `<key>` | both | `apps/desktop/src/i18n/en.ts` |
| `redesign.catalog.<key>` | redesigned only, over `<key>` | `apps/desktop/src/i18n/redesign/en.ts` |
| `redesign.<namespace>.<key>` | redesigned copy modules | each module in `i18n/redesign-copy-keys.ts` |

A former bundled language can also carry `redesign.catalog.<key>` where English has no redesign wording (its own overlay reworded that key). The sync keeps such a string while the English of `<key>` holds, removes it when that English changes, and never translates a missing one: every catalog key would qualify, and Desktop already falls back to `<key>`.

Desktop loads its main translated catalogs from packs. The former bundled languages (`ar de es fr ja ru zh zh-hant`) keep their TypeScript sources in hermes-agent as exporter input. To refresh the packs from them without a model call:

```bash
cd ../../../hermes-agent/apps/desktop && npx tsx <pack>/tools/language-packs/scripts/export_desktop.mts --core ../.. --out /tmp/desktop-export
cd <pack>/tools/language-packs && python scripts/regenerate_desktop.py --core ../../../hermes-agent --ref HEAD --exported /tmp/desktop-export
```

Use a fresh export directory and the same clean Desktop revision for both steps. Only missing keys with a known English source and valid formatting are imported. Existing translations stay; remaining gaps can reuse translations of identical English. `.source-sha` does not move.

A Desktop function is exported only as a pure `{0}`/`{1}` template. The exporter counts the rest by reason: `plural` (plural forms, conditionals), `typed` (needs its own argument type, such as `.toLowerCase()` or a lookup by id) and `structured` (returns an object or list, named on stderr). Copy that wraps a styled element in words is a plain slot string in Desktop, such as `sidebar.projects.branchOffBase: "branch off {0}"`, and is exported like any other string.

The sync reads the copy modules' English with `bun` from a `git archive` and no `node_modules`. Every third-party import is replaced by an inert stub. A copy module that needs a real package at import time fails the extraction, and the sync stops.

## Fixing a translation by hand

Edit a catalog at the repository root. From `tools/language-packs`, use the `core:`, `tui:`, `desktop:` or `web:` prefix with the dotted key:

```bash
python scripts/mark_human.py --core ../../../hermes-agent de core:gateway.reload_mcp.not_connected
```

## Running it locally

```bash
export I18N_LLM_API_KEY=...        # any OpenAI-compatible key; I18N_LLM_BASE_URL defaults to Nous inference
python scripts/sync.py --core ../../../hermes-agent --ref origin/main --dry-run
python scripts/judge_probe.py      # planted defects through the checks and the judge
python scripts/calibrate_checks.py ../../../hermes-agent   # what the checks refuse among already-shipped strings
python -m pytest tests -q
```

`scripts/seed.py` is the one-time import of a hermes-agent commit's bundled translations (already done).
Needs `bun` (the TUI's English is TypeScript) and `pyyaml`.

The default batch is capped at 8 model candidates per language; changed strings take precedence over backfill. Deferred strings remain in English. Use `--langs de ja` only with `--dry-run` so a partial sync cannot advance the shared checkpoint. Remove `--dry-run` only with a dedicated model key. Desktop plural/conditional wording, dashboard functions and arrays are not machine translated. Existing data outside the supported templates is retained. The pin step waits for the initial catalog entry and never merges a PR.

## Model choice

`config.yaml`. The translator is a cheap fast model; the judge must be a different vendor, since a model grading
its own output tends to pass it. A full 16-language sync of 19 changed strings cost about $0.18.