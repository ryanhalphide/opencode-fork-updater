# OpenCode Fork Updater

A standalone launcher and updater for custom OpenCode builds on Apple Silicon macOS. Install a local fork binary after checking its SHA-256, code signature, architecture and version channel. The updater keeps a previous build for rollback and restores it if the replacement fails readback.

## Requirements

- Apple Silicon macOS with Python 3.9 or newer, `codesign` and `lipo`.
- An existing OpenCode fork executable in a directory you own. The default path is `~/.opencode/bin/opencode`. Set `OPENCODE_FORK_BINARY` to use another path. The executable itself must be a regular file, and its filesystem must support hard links and atomic rename.
- An executable build for the same fork channel, plus its SHA-256 from a trusted release receipt. Fork builds must report versions such as `2.4.2-example-fork-20261129007` from `--version`. The suffix is an eight-digit date and a three- or four-digit build counter. The updater compares numeric version, date and build counter in that order.

## Install and use

Run these commands from the extracted source archive or a checkout.

```sh
mkdir -p "$HOME/.local/bin"
install -m 755 opencode-fork "$HOME/.local/bin/opencode-fork"
export PATH="$HOME/.local/bin:$PATH"
opencode-fork --version
```

Ordinary commands pass through to your installed fork with upstream auto-update disabled. For a manual update, set `release_sha256` to the digest from your fork maintainer's trusted release receipt and use your fork's own channel and artifact path.

```sh
opencode-fork upgrade --channel example-fork --artifact ./opencode-arm64 \
  --sha256 "$release_sha256" --dry-run

opencode-fork upgrade --channel example-fork --artifact ./opencode-arm64 \
  --sha256 "$release_sha256"
```

An upgrade prints the previous digest. To restore that build, set `previous_sha256` to the printed value.

```sh
opencode-fork rollback --channel example-fork --sha256 "$previous_sha256"
```

The updater serializes its own changes and swaps executable paths atomically. Restart running OpenCode processes to run the selected build. Point the launcher at a user-managed installation rather than a binary managed by another updater.

The trusted digest identifies the release. Signature verification checks the integrity of the Mach-O signature and permits ad-hoc signatures. macOS can still block execution under its local security policy. The updater requires the staged binary to run before replacing the installed one.

## Tests

Run `python3 -m unittest discover -s tests -v` on Apple Silicon macOS with the Xcode Command Line Tools. The suite compiles disposable Mach-O executables, signs them locally, and exercises the CLI in temporary directories.

## License

MIT. OpenCode is a separate project. This package contains the updater and its tests.
