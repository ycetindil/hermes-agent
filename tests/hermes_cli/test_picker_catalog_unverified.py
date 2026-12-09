"""Picker rows for a provider whose live catalog cannot be verified.

When live discovery degrades to the curated list, ``cached_provider_model_ids`` stores the
ids flagged as a curated fallback (see test_model_cache_fallback_rows). Presenting those
ids as the provider's catalog is misleading — the list is a placeholder for an outage, not
the account's models. The picker row must instead carry an explicit error state
(``models_status="catalog-unverified"``, an EMPTY models list, and an error naming the
failure) on every surface: ``list_authenticated_providers`` (dashboard
``/api/model/options``) and ``list_picker_providers`` (CLI /model picker). A verified live
catalog keeps the normal row.
"""

from __future__ import annotations

from unittest.mock import patch

import pytest

import hermes_cli.models as models_mod
from hermes_cli import model_switch
import hermes_cli.model_switch_providers as msp
from hermes_cli.inventory import build_model_options_payload, load_picker_context
from hermes_cli.model_switch_providers import list_authenticated_providers, list_picker_providers


@pytest.fixture(autouse=True)
def _reset_swr_state():
    with models_mod._swr_refresh_lock:
        models_mod._swr_refresh_inflight.clear()
    yield
    with models_mod._swr_refresh_lock:
        models_mod._swr_refresh_inflight.clear()


@pytest.fixture(autouse=True)
def _disable_live_custom_provider_model_probe(monkeypatch):
    """Keep picker fixtures independent of local model servers."""
    monkeypatch.setattr("hermes_cli.models.fetch_api_models", lambda *_a, **_kw: None)


_PROVIDER = "deepseek"
_FALLBACK_IDS = ["deepseek-chat", "deepseek-reasoner"]


def _picker_env(monkeypatch, tmp_path, live_result):
    """One authed provider (deepseek) visible to the picker, no real network, isolated
    HERMES_HOME. ``live_result`` is what the provider's live catalog fetch returns."""
    monkeypatch.setenv("HERMES_HOME", str(tmp_path))
    monkeypatch.setenv("DEEPSEEK_API_KEY", "test-key")
    monkeypatch.setattr(models_mod, "provider_model_ids", lambda provider, *, force_refresh=False: live_result)
    monkeypatch.setattr(
        "agent.models_dev.fetch_models_dev",
        lambda *a, **k: {_PROVIDER: {"env": ["DEEPSEEK_API_KEY"], "name": "DeepSeek"}},
    )
    monkeypatch.setattr("agent.models_dev.PROVIDER_TO_MODELS_DEV", {_PROVIDER: _PROVIDER})
    monkeypatch.setattr("hermes_cli.providers.HERMES_OVERLAYS", {})


def _row(rows, slug=_PROVIDER):
    return next((r for r in rows if r.get("slug") == slug), None)


# --- the detection helper (hermes_cli.models) -------------------------------------------


def _cache_entry(models, **extra):
    import time

    return {"fp": "fp", "at": time.time(), "models": list(models), **extra}


def test_helper_flags_a_fallback_entry_for_the_current_credentials():
    cache = {_PROVIDER: _cache_entry(_FALLBACK_IDS, fallback=True)}
    with patch.object(models_mod, "_load_provider_models_cache", return_value=cache), \
         patch.object(models_mod, "_credential_fingerprint", return_value="fp"):
        assert models_mod.provider_catalog_is_unverified_fallback(_PROVIDER) is True


def test_helper_ignores_a_verified_entry():
    cache = {_PROVIDER: _cache_entry(["live-model"])}
    with patch.object(models_mod, "_load_provider_models_cache", return_value=cache), \
         patch.object(models_mod, "_credential_fingerprint", return_value="fp"):
        assert models_mod.provider_catalog_is_unverified_fallback(_PROVIDER) is False


def test_helper_ignores_a_fallback_entry_left_by_other_credentials():
    cache = {_PROVIDER: _cache_entry(_FALLBACK_IDS, fallback=True)}
    with patch.object(models_mod, "_load_provider_models_cache", return_value=cache), \
         patch.object(models_mod, "_credential_fingerprint", return_value="other-fp"):
        assert models_mod.provider_catalog_is_unverified_fallback(_PROVIDER) is False


def test_helper_ignores_a_missing_entry():
    with patch.object(models_mod, "_load_provider_models_cache", return_value={}), \
         patch.object(models_mod, "_credential_fingerprint", return_value="fp"):
        assert models_mod.provider_catalog_is_unverified_fallback(_PROVIDER) is False


# --- the picker rows ---------------------------------------------------------------------


def test_fallback_catalog_yields_an_error_row_with_zero_model_ids(monkeypatch, tmp_path):
    _picker_env(monkeypatch, tmp_path, models_mod.CuratedFallbackModels(_FALLBACK_IDS))

    rows = list_authenticated_providers(refresh=True)

    row = _row(rows)
    assert row is not None, "the provider row must still be listed, as an error row"
    assert row["models"] == []
    assert row["total_models"] == 0
    assert row["models_status"] == "catalog-unverified"
    assert "could not be verified" in row["discovery_error"]
    for fallback_id in _FALLBACK_IDS:
        assert fallback_id not in row["models"]


def test_fallback_catalog_error_row_reaches_the_dashboard_payload(monkeypatch, tmp_path):
    _picker_env(monkeypatch, tmp_path, models_mod.CuratedFallbackModels(_FALLBACK_IDS))

    payload = build_model_options_payload(load_picker_context(), refresh=True)

    row = _row(payload["providers"])
    assert row is not None
    assert row["models"] == []
    assert row["models_status"] == "catalog-unverified"
    assert row["discovery_error"]


def test_live_catalog_yields_the_normal_row(monkeypatch, tmp_path):
    _picker_env(monkeypatch, tmp_path, ["deepseek-live-1"])

    rows = list_authenticated_providers(refresh=True)

    row = _row(rows)
    assert row is not None
    assert "deepseek-live-1" in row["models"]
    assert row.get("models_status") != "catalog-unverified"
    assert "discovery_error" not in row


def test_current_model_is_not_injected_into_an_error_row(monkeypatch, tmp_path):
    _picker_env(monkeypatch, tmp_path, models_mod.CuratedFallbackModels(_FALLBACK_IDS))

    rows = list_authenticated_providers(
        current_provider=_PROVIDER, current_model=_FALLBACK_IDS[0], refresh=True)

    row = _row(rows)
    assert row is not None and row["is_current"]
    assert row["models"] == [], "the finalize pass must not resurrect an unverified id"
    assert row["models_status"] == "catalog-unverified"


def test_error_row_survives_the_picker_empty_models_filter(monkeypatch):
    error_row = {
        "slug": _PROVIDER, "name": "DeepSeek", "is_current": False, "is_user_defined": False,
        "models": [], "total_models": 0, "source": "built-in",
        "models_status": "catalog-unverified", "models_source": "curated-fallback",
        "discovery_error": "Live model catalog could not be verified.",
    }
    monkeypatch.setattr(model_switch, "list_authenticated_providers", lambda **kw: [dict(error_row)])
    monkeypatch.setattr(msp, "list_authenticated_providers", lambda **kw: [dict(error_row)])
    monkeypatch.setattr("hermes_cli.models.fetch_openrouter_models", lambda *a, **kw: [])

    result = list_picker_providers()

    assert [p["slug"] for p in result] == [_PROVIDER]
    assert result[0]["models_status"] == "catalog-unverified"
