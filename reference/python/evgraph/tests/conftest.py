import pytest

from evgraph.adapters import _package_sites

_REAL_SITE_OPENER = _package_sites.build_opener


@pytest.fixture(autouse=True)
def no_installed_packs(monkeypatch):
    """Keeps results the same whether or not a real framework pack is installed."""
    monkeypatch.setattr("evgraph.packs.discovery.installed_files", lambda: [])


@pytest.fixture(autouse=True)
def outside_github_actions(monkeypatch):
    """Keeps messages the same on a laptop and in a workflow."""
    monkeypatch.delenv("GITHUB_ACTIONS", raising=False)


@pytest.fixture
def real_site_opener():
    """What the client for PyPI and npm uses outside the tests."""
    return _REAL_SITE_OPENER


@pytest.fixture(autouse=True)
def no_package_site(monkeypatch):
    """A scan without a stand-in for PyPI and npm fails instead of asking them."""

    class NoNetwork:
        def open(self, request, timeout=None):
            raise AssertionError(f"a test may not use the network: {request.full_url}")

    monkeypatch.setattr(_package_sites, "build_opener", NoNetwork)
