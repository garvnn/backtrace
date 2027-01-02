"""The price cache must not remember a failed download."""

import pandas as pd

from data import loader


def test_an_empty_download_is_retried_next_time(tmp_path, monkeypatch):
    good = pd.DataFrame({c: [1.0, 2.0] for c in ("Open", "High", "Low", "Close", "Volume")},
                        index=pd.DatetimeIndex(["2026-01-02", "2026-01-05"], name="Date"))
    answers = [pd.DataFrame(), good]
    monkeypatch.setattr(loader, "CACHE_DIR", str(tmp_path))
    monkeypatch.setattr(loader.yf, "download", lambda *a, **k: answers.pop(0))
    args = ("AAPL", "2026-01-01", "2026-01-06")
    assert loader.load_data(*args).empty
    assert len(loader.load_data(*args)) == 2
    assert len(loader.load_data(*args)) == 2  # from the cache: no answers are left


def test_an_empty_file_left_by_the_old_version_is_ignored(tmp_path, monkeypatch):
    (tmp_path / "AAPL_a_b_adj.csv").write_text("Date,Open,High,Low,Close,Volume\n")
    monkeypatch.setattr(loader, "CACHE_DIR", str(tmp_path))
    monkeypatch.setattr(loader.yf, "download", lambda *a, **k: pd.DataFrame())
    assert loader.load_data("AAPL", "a", "b").empty
