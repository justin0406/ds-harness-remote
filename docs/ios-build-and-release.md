# iOS build and release

The iOS client is an Expo app at `apps/ios`. It shares all of its application
code with the Android client through `packages/app-core`; `apps/ios` holds the native modules, WidgetKit extension and
iOS build identity: `app.json`, `app.config.js`, config plugins, the Hermes
wrapper scripts and the entry point.

## Layout

| Path | Contents |
| --- | --- |
| `packages/app-core` | Shared source: `src/`, `App.tsx`, renderer build scripts, the test suite |
| `apps/android` | Android shell: entry point, `app.json`, Android config plugins, native modules |
| `apps/ios` | iOS shell: entry point, `app.json`, `app.config.js`, iOS config plugins, Hermes scripts |

The native `ios/` project **is committed** (see below for how to regenerate it),
because Xcode Cloud builds the workspace straight from the repository. `Pods/`,
`build/` and `.xcode.env.local` stay ignored. Regeneration is always
`pnpm --dir apps/ios run generate:ios` (pinned to `--no-clean`); a bare
`expo prebuild --platform ios` deletes `ci_scripts/` and resets the team and
version settings.

## Signing is Xcode Cloud's job; Actions only verifies

Upstream GitHub Actions never signs and never uploads. The unsigned `ios-build` job
proves the app compiles on every relevant push, and Xcode Cloud — configured in
App Store Connect against `apps/ios/ios/DSHRemote.xcworkspace` — owns signing,
archiving and TestFlight distribution. Its bootstrap is
`apps/ios/ios/ci_scripts/ci_post_clone.sh`; see
[ios-xcode-cloud.md](ios-xcode-cloud.md).

No Apple credential is required by any workflow in this repository. The
repository-level `IOS_TEAM_ID` variable and `APP_STORE_CONNECT_*` secrets, if
configured, are inert: they would only be read by an Actions signing path if
one is ever reintroduced.

`EXPO_PUBLIC_*` values are inlined into the JavaScript bundle and are therefore
never secrets. `EXPO_PUBLIC_DSH_REMOTE_SERVER` overrides the default server for
a build; the in-app default stays user-editable.

Forks build without any configuration: the compile-verification job disables
code signing, and `app.config.js` omits `appleTeamId` when `APPLE_TEAM_ID` is
unset.

## Workflows

**`ci.yml` → `ios-build`** compiles the app unsigned on every pull request or
branch push that touches `apps/ios`, `packages/app-core`, the shared packages,
`patches/` or the lockfile. It needs no Apple credentials, so it runs for fork
pull requests and fork branches alike. It proves the app still builds; it
cannot produce an installable artifact.

A `v*` tag does **not** run this workflow: a tag is the release signal consumed
by Xcode Cloud (signed archive and TestFlight) and, on the upstream repository,
by `release.yml`. Documentation-only changes skip CI entirely via
`paths-ignore`.

macOS runners bill at ten times the Linux rate, which is why the job stays
behind a path filter.

## Version coupling

A release tag requires these to agree:

- `package.json`, `packages/plugin/package.json`, `packages/tui/package.json`
- `packages/app-core/package.json`
- `apps/android/package.json` and `apps/android/app.json` (`expo.version`)
- `apps/ios/package.json` and `apps/ios/app.json` (`expo.version`)

and these to match each other:

- `apps/android/app.json` → `expo.android.versionCode`
- `apps/ios/app.json` → `expo.ios.buildNumber`

`release.yml` enforces both, and additionally rejects an `expo.ios` section in
`apps/android/app.json` so the retired copy cannot drift back.

Xcode Cloud auto-increments the TestFlight build number, so
`expo.ios.buildNumber` acts as a floor rather than the shipped value.

`generate:ios` syncs `Info.plist` (`CFBundleShortVersionString` and
`CFBundleVersion`), but `MARKETING_VERSION` and `CURRENT_PROJECT_VERSION` in
`apps/ios/ios/DSHRemote.xcodeproj/project.pbxproj` must be updated manually in
both the Debug and Release configurations.

## Native configuration that must stay declarative

Regenerating `ios/` means anything hand-edited in Xcode is lost. These are the
non-obvious pieces and where they live:

- **Attention widget.** `plugins/with-attention-widget.js` embeds the WidgetKit
  extension. Device signing must cover both the app bundle identifier and its
  `.attention` extension. Local ActivityKit updates require no push entitlement.
- **Scene lifecycle.** `plugins/with-ios-scene-lifecycle.js` plus
  `plugins/ios-scene-lifecycle.swift` move React Native startup into
  `scene(_:willConnectTo:options:)`. Without it the app traps at launch on
  iOS 27 with *"UIScene life cycle is required for apps built with this SDK"*.
  The `UIApplicationSceneManifest` in `app.json` is the other half; the manifest
  alone yields a blank window. The plugin throws if the Expo template changes
  underneath it.
- **Background grace.** `plugins/with-background-connection-grace.js` adds a
  short `beginBackgroundTask` window so the WebSocket survives a brief
  backgrounding. Deliberately not a `UIBackgroundModes` declaration: iOS grants
  no indefinite background mode for WebSockets.
- **Hermes build phase.** `plugins/with-ios-build-diagnostics.js` marks the
  `hermes-engine` framework-replacement phase always-out-of-date, so switching
  Debug/Release cannot reuse the wrong binary.
- **Hermes global declarations.** `plugins/with-ios-hermes-globals.js` re-adds
  `HERMES_CLI_PATH` to the generated `.xcode.env`, pointing at
  `scripts/hermesc-with-globals.sh`. That wrapper passes
  `-include-globals=scripts/hermes-runtime-globals.js` so the bundler keeps
  undefined-variable diagnostics on while still declaring the globals React
  Native installs at runtime. Keep the wrapper executable.
- **Privacy manifest.** `expo.ios.privacyManifests` in `app.json` generates
  `PrivacyInfo.xcprivacy`. Prebuild writes that file only when the key is
  present.
- **Deployment target.** iOS 16.4, via `expo-build-properties`. If Xcode reports
  a mismatch against Expo modules, re-run `pod install` rather than raising it.
- **Plugin order matters.** `with-background-connection-grace` must come before
  `with-ios-scene-lifecycle`: the grace plugin inserts before an anchor the
  scene plugin's regenerated region would otherwise swallow.

## Dependency patches

`patches/` carries five pnpm patches applied by `pnpm install`. All five touch
only `ios/`, `apple/` or CocoaPods ruby scripts, so the Android build is
unaffected:

| Patch | Effect |
| --- | --- |
| `react-native-webview@13.16.1` | Fixes an always-zero data-detector mask that disabled every data-detector option. A behavior fix, not cosmetic |
| `react-native@0.86.2` | CocoaPods `rncore.rb` build warnings |
| `react-native-safe-area-context@5.7.0` | Fabric component-view warnings |
| `expo-localization@57.0.1` | iOS localization module warnings |
| `expo-modules-autolinking@57.0.10` | Project integrator warnings |

Re-verify them on any dependency upgrade. Never apply them by editing
`node_modules/` or `Pods/` directly.

## Building locally

```sh
pnpm install --frozen-lockfile
pnpm --filter './packages/**' -r build
pnpm --filter @ds-harness-remote/app-core run build:renderers
APPLE_TEAM_ID=857C9KMARL pnpm --dir apps/ios run generate:ios
(cd apps/ios/ios && pod install)
pnpm --dir apps/ios run ios          # or open apps/ios/ios/DSHRemote.xcworkspace
```

Set `APPLE_TEAM_ID` first for a device build; a simulator build does not need
it. Without `DSH_INTELLIGENT_UI_RENDERER_BUNDLE` the Intelligent UI renderer
falls back to a disabled stub: Release still compiles, but those cards do not
render.

## Checks

```sh
pnpm --filter @ds-harness-remote/app-core check   # renderers + data planes + tsc
pnpm --filter @ds-harness-remote/app-core test
pnpm --dir apps/ios check                  # tsc over the shell
```

## Xcode Cloud

The committed workspace includes the Xcode Cloud bootstrap for signed archives and TestFlight distribution. See the [workflow setup](ios-xcode-cloud.md).

## Fork workflow: unsigned IPA releases (`justin0406/ds-harness-remote`)

The fork adds three workflows on top of the upstream ones above. Two build and
attach **unsigned** IPAs to the fork's own GitHub Releases; the third keeps
fork `main` close to upstream. Nothing is signed, submitted to Apple, or
published to npm/upstream.

- `ios-unsigned-ipa.yml` builds on `macos-26-intel` and uploads the IPA as a
  workflow artifact on manual runs. On `v*` tag pushes the read-only `ipa` job
  builds and validates the artifact; a separate `publish` job with
  `contents: write` attaches `dsh-remote-ios-<tag>-unsigned.ipa` to that tag's
  fork Release. Every action is pinned to a full commit SHA; Dependabot keeps
  the pins current (`.github/dependabot.yml`, grouped daily PR).
- `follow-upstream-release.yml` runs daily at 00:00 UTC and accepts
  `dry_run=true`. It selects stable upstream releases that still have no
  non-empty `.ipa` asset on the fork: missing tags among the newest 2 upstream
  stable releases, plus any tag that already has a fork release without an
  `.ipa` asset. There is no "highest fork release with IPA" baseline gate, so
  an older tag that failed once is not skipped forever; every missing tag is
  printed and written to the step summary. Tags with an open issue labeled
  `upstream-follow-blocked` are skipped. For each candidate the job merges the
  upstream tag into fork `main` (merge-tree pre-check, guard re-check, push
  retry after syncing `origin/main`), pushes a tag on that merge commit, and
  dispatches `ios-unsigned-ipa.yml` unless that commit already has an active
  run. One tag failing never stops the remaining tags. Failed tags create or
  update an issue labeled `upstream-follow-failed`; after 5 failed attempts
  the issue also gets `upstream-follow-blocked` and the tag is no longer
  retried until a maintainer closes the issue. A later successful run closes
  the open failure issue.
- `sync-upstream-main.yml` runs weekly (Monday 00:00 UTC, 08:00 Asia/Shanghai)
  and accepts `workflow_dispatch` with `open_pr=true` (default `false`). The
  scheduled run is read-only: it runs `check_upstream_guards.py` on fork `main`
  and on `upstream/main`, runs `git merge-tree --write-tree` against
  `upstream/main`, lists upstream workflow changes since the merge base, and
  writes the result to the step summary. A conflict or a missing upstream guard
  fails the run so the outcome is visible; nothing is pushed. Only a manual
  dispatch with `open_pr=true` merges `upstream/main` locally, re-checks the
  guards on the merge result, pushes the `sync/upstream-main` branch (never
  `main`) and opens or refreshes a pull request for review. Merging that pull
  request is a human decision; between syncs the fork can still trail upstream
  by some commits.

### Tag drift for `v0.6.12`

The existing fork tag `v0.6.12` points at `47f0969` (the unsigned-IPA CI
commit, parent `987bcd7`), which is 38 commits ahead of upstream `v0.6.12`
(`c93c5288`). The current Release asset
`dsh-remote-ios-v0.6.12-unsigned.ipa` was therefore built from that newer tree
and is not byte-comparable with the upstream tag by name alone. Later fork tags
are created on the merge commit produced by `follow-upstream-release.yml`: they
share the upstream tag name but carry the fork's workflow files and any prior
fork commits. When auditing a fork IPA, check the Release tag's commit, not
just the version string.

### Upstream-only workflows to disable in the fork

The fork inherits upstream workflows through those merges. They guard
themselves with `github.repository == 'liguobao/ds-harness-remote'`, and
`.github/scripts/check_upstream_guards.py` fails the follow-up run if any of
those guards disappears (checked after checkout and after every merge, before
pushing). Disable the upstream-only workflows in fork settings so they are not
even scheduled to skip:

```sh
gh workflow disable release.yml              -R justin0406/ds-harness-remote
gh workflow disable publish-p2p.yml          -R justin0406/ds-harness-remote
gh workflow disable harmony-hap.yml          -R justin0406/ds-harness-remote
gh workflow disable comment-watch.yml        -R justin0406/ds-harness-remote
gh workflow disable haru-e2e.yml             -R justin0406/ds-harness-remote
gh workflow disable repository-contracts.yml -R justin0406/ds-harness-remote
```

| Workflow | Why disable |
| --- | --- |
| `release.yml` | Upstream npm/GHCR/Release publishing with `contents`, `id-token` and `packages: write`; the fork publishes only its own unsigned IPA Releases |
| `publish-p2p.yml` | Upstream npm publish through OIDC; the fork does not publish packages |
| `harmony-hap.yml` | Upstream HarmonyOS build/publish on self-hosted runners |
| `comment-watch.yml` | Upstream issue-comment watcher on a 30-minute schedule |
| `haru-e2e.yml` | Upstream Android E2E on self-hosted runners |
| `repository-contracts.yml` | Read-only contract checks that only add runner time after every follow merge (optional to keep) |

Keep `ios-unsigned-ipa.yml`, `follow-upstream-release.yml` and
`sync-upstream-main.yml` (fork-owned) and `harmony-runner-window.yml`
(reusable helper, `permissions: {}`). `ci.yml` is
read-only and may stay if upstream regression signal is wanted. Disabling is by
workflow file name; after upstream renames or adds workflows, review
`gh workflow list -R justin0406/ds-harness-remote` again.
