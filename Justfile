set shell := ["bash", "-euo", "pipefail", "-c"]
set default-list := true

# Install locked dependencies and build locally. External destinations are optional.
install:
    #!/usr/bin/env bash
    set -euo pipefail
    uv sync --locked --no-dev --compile-bytecode
    # Perform the normal checkout sweep before warming the editable sources.
    # Read no old bytecode or user profile while computing the launch marker.
    (
        sweep_home="$(mktemp -d)"
        trap 'rm -rf -- "$sweep_home"' EXIT
        env -i PATH="$PATH" HOME="$sweep_home" HGNULL_HOME="$sweep_home/profile" \
            .venv/bin/python -I -B -X pycache_prefix="$sweep_home/pycache" -c \
            'from hermes_cli.main_web_build import _sweep_stale_bytecode_if_checkout_changed as sweep; sweep()'
    )
    .venv/bin/python -I -m compileall --invalidation-mode checked-hash -q *.py agent tools hermes_cli gateway tui_gateway cron acp_adapter plugins providers hermes_platform hermes_agent pm persistence session_rules utils browser speech approval bots terminal_backends
    CI=true LEFTHOOK=0 pnpm install --frozen-lockfile
    if [[ "$(uname -s)" == Darwin && -n "${HGNULL_APP_INSTALL_DIR:-}" && "${HGNULL_SKIP_APP_INSTALL:-0}" != 1 ]]; then
        pnpm build
        node scripts/build-macos-app.mjs --install
    else
        just build
    fi
    for cli in hgnull hgnull-acp; do
        test -x ".venv/bin/$cli"
        if [[ -n "${HGNULL_BIN_DIR:-}" ]]; then
            link="$HGNULL_BIN_DIR/$cli"
            if [[ -L "$link" && "$(readlink "$link")" == "$PWD/.venv/bin/$cli" ]]; then
                continue
            fi
            if [[ -e "$link" || -L "$link" ]]; then
                echo "Refusing to overwrite $link" >&2
                exit 1
            fi
        fi
    done
    if [[ -n "${HGNULL_BIN_DIR:-}" ]]; then
        mkdir -p "$HGNULL_BIN_DIR"
        for cli in hgnull hgnull-acp; do
            link="$HGNULL_BIN_DIR/$cli"
            if [[ ! -L "$link" ]]; then
                ln -s "$PWD/.venv/bin/$cli" "$link"
                echo "Linked $link to $PWD/.venv/bin/$cli"
            fi
        done
    fi

# Build the dashboard and terminal UI, plus dist/hgnull.app on macOS.
build:
    pnpm build
    @if [ "$(uname -s)" = "Darwin" ]; then node scripts/build-macos-app.mjs; fi

# Check manifests, source files, lockfiles and built assets.
audit-privacy:
    if [ -x .venv/bin/python ]; then .venv/bin/python scripts/audit-privacy.py; else python3 scripts/audit-privacy.py; fi

# Test local startup and request handling in an OS sandbox.
test-egress:
    #!/usr/bin/env bash
    set -euo pipefail
    export HGNULL_REQUIRE_OS_SANDBOX=1
    if [[ -n "${HGNULL_TEST_PYTHON:-}" ]]; then
      PY="$HGNULL_TEST_PYTHON"
    elif [[ -x ".venv/bin/python" ]]; then
      PY=".venv/bin/python"
    else
      PY="$(command -v python3)"
    fi
    "$PY" scripts/test-egress.py --python "$PY"

# Merge a dated release tag or full commit SHA for local review.
sync-upstream ref:
    #!/usr/bin/env bash
    set -euo pipefail
    REF={{ quote(ref) }}
    if [[ "$REF" =~ ^[0-9a-fA-F]{40}$ ]]; then
      python3 scripts/sync-upstream.py --sha "$REF"
    else
      python3 scripts/sync-upstream.py -- "$REF"
    fi

# Build and run the static and runtime checks.
check: build audit-privacy test-egress
