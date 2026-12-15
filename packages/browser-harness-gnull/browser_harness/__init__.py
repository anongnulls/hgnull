"""Browser Harness core package."""

# Enforce hgnull egress and subprocess hardening inside vendored browser-harness
# entrypoints (including detached `python -m browser_harness.daemon` / `.run`).
try:
    import hgnull_hardening as _hgnull_hardening

    _hgnull_hardening.install()
except Exception:
    pass
