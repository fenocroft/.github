# Shared plugin release workflow

First-party plugin repositories call `.github/workflows/release-plugin.yml` on stable `vMAJOR.MINOR.PATCH` tags. The tag must already exist in the caller repository, whose name must be `fenocroft/feno-mcp-<slug>`. The slug follows the WP15 ID pattern (2–32 lowercase letters, digits, `_` or `-`). For automatic catalog PRs configure a repository or organization secret `CATALOG_PR_TOKEN`: a GitHub App installation token or PAT with **contents write** and **pull requests write** on `fenocroft/feno-plugins`. The plugin repository's `GITHUB_TOKEN` needs **contents write**. Catalog repository settings must allow the token to create PRs.

Example caller `.github/workflows/release.yml`:

```yaml
name: Release
on:
  push:
    tags: ['v*']
permissions:
  contents: write
  packages: write # caller permission ceiling; only the image publication job uses this
jobs:
  release:
    uses: fenocroft/.github/.github/workflows/release-plugin.yml@main
    with:
      slug: forgejo
      language: rust # rust or go
      container: true # optional, defaults to false
    secrets:
      CATALOG_PR_TOKEN: ${{ secrets.CATALOG_PR_TOKEN }}
```

## Plugin contract

- Commit valid JSON in `server.json` with `name` equal to `dev.fenocroft/<slug>`. The published copy gets its `version` from the tag, without changing the checked-in file.
- Rust builds `--bin feno-mcp-<slug>` from the workspace, requires a lockfile, clippy, cargo-deny configuration (if needed), and an `rmcp` dependency resolved at 3.6.0 or later. Tests, clippy, resolved version checks and `cargo deny check advisories` run before building. Rust plugins must support musl builds without dynamic libraries.
- Go builds the root package (`go build .`); `go.mod` controls the Go version. Go tests and vet run before building. Both languages run with native amd64/arm64 runners; Go builds with CGO disabled.
- Running the executable with `--tools-json` must exit successfully and print **only** a JSON array of tool definitions, each having a nonempty `name` and an object `inputSchema`. The schemas must match on both architectures. The complete array is copied to `schemas/tools/<slug>.json` in the catalog PR. Metrics exclude names beginning `feno_chat.`; the visible tool count and `ceil(compact visible JSON UTF-8 bytes / 4)` token estimate are written to the manifest. This is a reproducible estimate, not an exact model tokenizer.
- Visible token caps are 600 for discord, slack, telegram, whatsapp, matrix and ntfy (also at most three visible tools); 1,100 for github, forgejo and gitlab; 800 for linear; 750 for sentry; 700 for systemd; 650 for containers; and 1,500 for other slugs.
- The catalog must already contain `plugins/official/<slug>.toml` with matching official identity and native binary distribution. Missing archive tables are created. The workflow preserves other TOML fields and comments, sets `pending_first_release = false`, and replaces both archive URLs and SHA-256 hashes with hashes computed directly from the published artifacts. Released entries must also have accurate `plugin.license` and `capabilities.mcp_protocol` fields: add these to pending manifests before release, since they cannot be inferred safely by the workflow and catalog CI requires them.

Each architecture produces a static binary verified with `readelf` (no interpreter or `NEEDED` entries), a `.deb`, `.rpm`, and `.tar.zst` containing the executable at archive root. Packages install to `/usr/bin` and recommend `feno`. The release also contains `server.json` and `SHA256SUMS` for all release assets except the checksum file itself. With the token configured, successful release creation opens a catalog PR; catalog validation and merge remain the catalog repository's responsibility.

Without `CATALOG_PR_TOKEN`, publication still runs. Use `scripts/release.py update` with the published native archives, `measured-tools` workflow artifact and (for container releases) `--oci-digest` from `oci-digest` to update the catalog manually.

## Container delivery

The release includes checksummed `*.oci.tar` archives for direct loading with `podman load -i` in addition to GHCR.

Set `container: true` for the 11 network-facing plugins. `systemd` and `containers` are native-only and are rejected if this input is enabled. The default is `false`. GitHub validates the caller's permission ceiling even for skipped jobs, so all callers declare `packages: write`. Only the container publication job requests that permission; native-only runs skip it. GHCR must allow the caller repository's Actions token to create or write the package.

On each native runner the workflow copies the **same verified executable** into the shared scratch `Containerfile`, together with that runner's system CA bundle. The image has an OCI source label, numeric nonroot user `65532:65532`, and the executable as its entrypoint. It exports an OCI archive, loads that archive into the local container engine, runs `--tools-json` without network access and with a read-only root filesystem, and compares its JSON with the native result. No plugin compilation is repeated. The container has no shell or other OS utilities.

After the GitHub Release, the workflow pushes the two tested OCI archives to GHCR and publishes a multi-platform index tagged `ghcr.io/fenocroft/feno-mcp-<slug>:v<version>`. It validates the resulting index contains linux/amd64 and linux/arm64 and supplies its immutable digest to the catalog PR as `distribution.oci_image = "ghcr.io/fenocroft/feno-mcp-<slug>@sha256:..."`, retaining `kind = "native_binary"` and both native archive pins. Intermediate per-architecture `build-<run>-<attempt>-<arch>` tags are also published. Catalog and CLI consumers must support this dual-delivery manifest before merging the PR.

## Dry run

Set `dry_run: true` in the caller's `with` block and trigger it on a branch (for example with `workflow_dispatch` or a branch push). The token secret may be omitted. Tests, both builds, static checks, packaging, cross-architecture schema comparison, and release assembly run with synthetic tag `v0.1.0`; publication and catalog jobs are skipped. Download the `assembled-release` and `measured-tools` workflow artifacts to inspect the output. With `container: true`, independently downloadable `oci-x86_64-unknown-linux-musl` and `oci-aarch64-unknown-linux-musl` artifacts contain the tested OCI archives; no GHCR login or push occurs. For example, load an archive on a matching host with `skopeo copy oci-archive:<archive>.tar docker-daemon:feno-plugin:test` and run `docker run --rm feno-plugin:test --tools-json`. The repository name must still match the slug. Dry runs do not verify GitHub release or GHCR permissions, registry publication, or catalog changes.

The workflow checks out its helpers from `fenocroft/.github@main`, matching the documented caller ref. Protect `main`; changes to the helpers affect subsequent runs. A failure after publication can be recovered by re-running the failed container-publication or catalog job using retained workflow artifacts; a failed GitHub publish job must be investigated before retrying because an existing GitHub Release is not overwritten. Never move an already published tag or replace its release assets or OCI index behind catalog hashes.

## Local helper tests

```sh
python3 -m venv .venv
.venv/bin/pip install tomlkit==0.13.2
.venv/bin/python -m unittest discover -s tests -v
```

`python3 scripts/release.py --help` describes the individual validation and catalog update commands. The full workflow requires GitHub-hosted x86-64 and ARM runners, release permissions, and access to the catalog; helper tests do not publish anything.
