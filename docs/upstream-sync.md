# Syncing with upstream Mailspring

BetterMailspring is an offline-only fork of
[Foundry376/Mailspring](https://github.com/Foundry376/Mailspring). Upstream merges often, so
the fork is arranged to keep its footprint in upstream's files small.

## Merging upstream

```bash
scripts/sync-upstream.sh
```

Merge rather than rebase: the merge records which upstream commit the fork has reached, and
rerere replays conflict resolutions from earlier merges.

The script creates a `sync/upstream-<date>` branch, merges `upstream/master`, and:

- keeps explicitly declared cloud files deleted, including newly added files in removed packages
- restores declared compatibility exports to their local implementations
- resolves package manifests: upstream's version and dependencies with the fork's branding fields
- applies the fork's desktop-entry substitutions, templating upstream's hardcoded names
- regenerates `package-lock.json` and `app/package-lock.json` if they conflict
- reports upstream edits and new specs for replaced features, including changes that merge cleanly
- lists staged additions that look cloud-related, with file locations
- turns on rerere and `zdiff3` conflict markers for this clone

It stops before committing. Unknown conflicts, including undeclared modify/delete conflicts,
stay unresolved. Resolve these manually, then stage the resolutions and verify the actual index:

```bash
git add <resolved files>
scripts/sync-upstream.sh --verify
npm run typecheck && npm run lint:check && npm test
python3 -m unittest discover -s scripts -p 'test_upstream_policy.py'
```

Install dependencies first if package manifests or lockfiles changed. `--verify` refuses
unresolved conflicts, unstaged tracked edits, missing staged local implementations/specs,
changed compatibility exports, reintroduced removed files, manifest branding that drifted,
untemplated desktop entries, and a mailsync submodule bump lost to staging. It reruns the
source/spec review and cloud scan after resolution, when Git can include the resolved hunks.
Cloud mentions are review hints: compatibility code can legitimately reference a disabled
service.

To reapply only the declared policy during an in-progress merge:

```bash
scripts/sync-upstream.sh --resolve
```

Both commands default to `MERGE_HEAD`, falling back to `upstream/master` outside a merge.
For a historical review, supply the previous merge base and incoming commit explicitly:

```bash
scripts/sync-upstream.sh --verify --base <previous-upstream-commit> --upstream <incoming-commit>
```

Read the list of kept-deleted files. A change there can be a bug fix that also applies to code
the fork kept.

## Policy and compatibility contracts

`scripts/upstream-policy.json` records each feature's reason, local implementations and specs,
exact compatibility exports, removed paths, and upstream paths to review. A `/**` removal
covers a whole intentionally absent package or directory; other removals name individual
files. Add a removal only when that whole scope is intentionally absent. The resolver never
guesses that a new modify/delete conflict should be deleted.

The Views home lives in `home/local-views-home.tsx` and is selected by `views-root.tsx`.
`home/views-home.tsx` provides the old import name without loading hosted authoring modules.
The signature photo picker lives in `lib/local-signature-photo-picker.tsx`;
`lib/signature-photo-picker.tsx` re-exports it so the fork's rewrite never conflicts. The
auto-update stub is declared as a redirect on `src/browser/autoupdate-manager.ts`, and its
spec is `app/spec/local-autoupdate-manager-spec.ts`; the upstream spec path is declared
removed, so incoming updater expectations cannot silently attach. The quota-free store lives
in `app/src/fork/local-feature-usage-store.ts`, implements
`feature-usage-contract.ts`, and is re-exported from upstream's public module path. These
small exports still differ from upstream's source; the manifest handles their conflicts
deterministically and reports incoming edits for manual review. Keep upstream API additions
that callers need in the contract. Do not import upstream cloud implementations to derive
runtime types or instantiate them as a fallback.

The `branding` feature resolves `package.json` and `app/package.json` conflicts by taking
upstream's version and dependencies with the fork's declared `name`, `productName`, and
`desktopName`, and templates upstream's hardcoded `mailspring` names in the Linux desktop
entry to `<%= name %>`. Add a new desktop Exec/scheme line to its substitution rules rather
than resolving the file by hand again.

Fork-specific identity, quota, and autoupdate tests have `local-` filenames. Their upstream
counterparts are declared removed, so incoming subscription expectations cannot silently
attach to a local replacement. Newly added specs matching the feature's review patterns are
listed for review; they are not automatically discarded.

MCP's upstream tool definitions remain intact. `local-tool-overrides.ts` applies the fork's
policy in `defineTool` before registration: omit link analytics and substitute historical
open-receipt reads. Overrides use the common audit/access-level wrapper and enforce the same
account/folder access checks. Retained definitions do no network work on module load and
unsupported handlers are never registered. Review changes to imports and initialization as
well as handlers whenever upstream edits this module.

## Rules that keep merges easy

- **Put new code in new files.** Call it from upstream code with as few lines as possible.
- **Never reformat upstream code.** Prettier fixes in `app/src/browser/main.js` or
  `app/build/build.js` conflict for no benefit.
- **Prefer disabling to deleting.** If code becomes dead once a feature is off, leaving it
  costs nothing. Delete it only if it would send data off the device or it needs a removed
  module.
- **Do not reindent upstream blocks.** Hide or skip them another way, as `no-menu` does for
  `ButtonDropdown`.
- **Leave `app/lang/*.json` alone.** `localized()` falls back to the English string, so new
  strings work without an entry.
- **Add styles to `app/static/style/fork.less`** or a file it imports, not `workspace.less`.

## Where the fork lives

| Area | Location |
| --- | --- |
| Styles | `app/static/style/fork.less`, `linux-headerbar.less`, `components/styled-menu.less` |
| Menus | `app/src/styled-menu.ts`, installed by one line in `window-bootstrap.ts` |
| Harper | `app/src/harper-*.ts`, `composer-grammar-check/`, `preferences/lib/tabs/harper-*` |
| Account backup and storage | `app/src/account-backup.ts`, `account-storage-usage.ts`, `preferences/lib/tabs/preferences-accounts-backup.tsx`, `account-storage-label.tsx` |
| Mozilla ISPDB lookup | `onboarding/lib/mozilla-ispdb.ts`, called from `TryThunderbirdAutoconfig` |
| Local Views home | `views/lib/home/local-views-home.tsx`, selected in `views-root.tsx` |
| Local signature photo picker | `composer-signature/lib/local-signature-photo-picker.tsx`, re-exported by `signature-photo-picker.tsx` |
| Disabled auto-update | `app/src/browser/autoupdate-manager.ts` stub, declared as a redirect; spec is `local-autoupdate-manager-spec.ts` |
| Quota compatibility | `app/src/fork/feature-usage-contract.ts`, `local-feature-usage-store.ts` |
| MCP exclusions and historical receipts | `mcp-server/lib/local-tool-overrides.ts` |
| Sync policy | `scripts/upstream-policy.json`, `scripts/upstream_policy.py` |
| Arch package | `app/build/create-arch-package.js`, `app/build/resources/linux/arch/` |
| Branding | `app/package.json` names and desktop-entry templates, resolved by the `branding` policy feature |

## Intentional differences that remain

These edits to upstream files can conflict. Preserve the fork's behavior while incorporating
applicable upstream fixes; use the manifest only for explicitly declared exports and removals.

- **Removed cloud features:** Mailspring ID, subscriptions, translation, thread and view sharing,
  link tracking, the Views agent, Sentry reporting, and auto-update.
- **`mailsync-process.ts`:** mailsync gets no identity or identity server, so nothing
  authenticates to Mailspring's servers.
- **`app/build/build.js`, `app/src/browser/`:** names come from `package.json`, so they follow
  the branding. Sentry source map upload stays in `build.js`, but only runs if
  `SENTRY_AUTH_TOKEN`, `SENTRY_ORG`, and `SENTRY_PROJECT` are set.
- **`composer-editor.tsx`:** `spellCheck={false}`, plus Harper's editor registration.
- **`contact-profile-photo.tsx`:** no gravatar layer, so nothing fetches a remote avatar.
- **`webview.tsx`:** a generic loading message, without the identity server's URL.
- **`package.json` (root):** the `bettermailspring-root` name and the `build:arch` script.
