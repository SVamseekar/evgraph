import pytest


@pytest.fixture(autouse=True)
def no_installed_packs(monkeypatch):
    """Keeps results the same whether or not a real framework pack is installed."""
    monkeypatch.setattr("evgraph.packs.discovery.installed_files", lambda: [])
