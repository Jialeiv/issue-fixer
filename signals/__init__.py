"""Signal layer: project-defined multi-source signals → de-duplicated, enriched
candidates → needs-review issues. The issue-driven upstream of fixer.

Per ADR docs/decisions/2026-05-25-signal-layer-ownership.md: lives here (not in
the host app), config defines the boundary, and each backend is one SignalSource.
"""
