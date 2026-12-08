"""The language matrix never claims more than the components declare."""

from __future__ import annotations

from scripts.language_matrix import build, render


def test_matrix_claims_only_what_components_support(imported_db, tmp_path):
    m = build(imported_db, tmp_path / "missing.toml", tmp_path)   # defaults, no saved results
    rows = {r["language"]: r for r in m["rows"]}
    assert m["total_retailers"] == 100 and m["ai_routed_retailers"] == 30
    assert m["verified_end_to_end_retailers"] == 0           # nothing verified on the laptop yet
    assert rows["Odia"]["stt"].startswith("unsupported") and rows["Odia"]["status"] == "unsupported"
    for lang in ("Tamil", "Telugu", "Marathi", "Gujarati", "Malayalam", "Kannada", "Bengali",
                 "Assamese"):
        assert rows[lang]["routing"] == "human queue" and rows[lang]["status"].startswith("unsupported")
    assert rows["Hindi"]["routing"] == "AI calls"
    assert rows["Hindi"]["status"] == "not tested"            # no evidence given -> no claim
    assert "Text passes are not voice passes" in render(m)


def test_voice_verified_counts_only_with_text_evidence(imported_db, tmp_path):
    m = build(imported_db, tmp_path / "missing.toml", tmp_path, frozenset({"Hindi"}))
    assert m["verified_end_to_end_retailers"] == 0     # no acceptance results -> no claim
