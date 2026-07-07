"""Instantiate SignalSource objects from a project's config ``signals:`` list.

Two ways a source type becomes available:

1. **Built-ins** shipped in this repo (see ``_BUILTINS``). ``prometheus`` is the
   reference source — it polls any Prometheus-compatible HTTP API and turns
   threshold breaches into :class:`~signals.contract.CandidateSignal` objects,
   so the framework is runnable out of the box with zero internal dependencies.

2. **Third-party sources** registered via Python entry points under the
   ``issue_fixer.signal_sources`` group. A plugin package exposes a factory:

       # pyproject.toml of your plugin package
       [project.entry-points."issue_fixer.signal_sources"]
       my_apm = "my_pkg.sources:build_my_apm"

   The factory has signature ``factory(entry: dict, *, service: str) -> SignalSource``
   and receives the raw config dict for that ``signals:`` entry. This is how
   environment-specific sources (your APM, your slow-query log, your alerting
   backend) plug in without forking the framework.

Unknown / not-yet-installed types are skipped with a log, never an error, so a
shared config can name sources that only some deployments have installed.
"""
from __future__ import annotations

import logging
from importlib.metadata import entry_points
from typing import Any, Callable

from signals.contract import SignalSource
from signals.sources.prometheus import PrometheusScanSource

log = logging.getLogger(__name__)

_ENTRY_POINT_GROUP = "issue_fixer.signal_sources"

# Built-in factories: type string -> factory(entry, *, service) -> SignalSource
_BUILTINS: dict[str, Callable[..., SignalSource]] = {
    "prometheus": lambda entry, *, service: PrometheusScanSource(
        service=service,
        base_url=entry["base_url"],
        queries=entry["queries"],
        site=entry.get("site", ""),
        timeout=float(entry.get("timeout", 10.0)),
    ),
}


def _load_entry_point_factories() -> dict[str, Callable[..., SignalSource]]:
    factories: dict[str, Callable[..., SignalSource]] = {}
    try:
        eps = entry_points(group=_ENTRY_POINT_GROUP)
    except TypeError:  # pragma: no cover - py<3.10 selection API
        eps = entry_points().get(_ENTRY_POINT_GROUP, [])  # type: ignore[attr-defined]
    for ep in eps:
        try:
            factories[ep.name] = ep.load()
        except Exception as e:  # pragma: no cover - defensive
            log.error("failed to load signal source plugin %r: %r", ep.name, e)
    return factories


def build_sources(signals_cfg: list[dict[str, Any]], *, service: str) -> list[SignalSource]:
    factories = {**_BUILTINS, **_load_entry_point_factories()}
    sources: list[SignalSource] = []
    for entry in signals_cfg or []:
        t = entry.get("type", "")
        factory = factories.get(t)
        if factory is None:
            log.info("signal source %r not available (no built-in or plugin); skipping", t)
            continue
        try:
            sources.append(factory(entry, service=service))
        except Exception as e:
            log.error("failed to build signal source %r: %r", t, e)
    return sources
