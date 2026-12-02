import pytest
from fastapi.testclient import TestClient

from app.catalog.service import CatalogService
from app.core.config import Settings
from app.main import create_app


@pytest.fixture()
def settings(tmp_path) -> Settings:
    return Settings(data_dir=tmp_path / "data")  # isolated store per test; never touches the real data/ directory


@pytest.fixture()
def service(settings) -> CatalogService:
    return CatalogService.default(settings)  # fresh registry per test


@pytest.fixture()
def client(settings, service) -> TestClient:
    return TestClient(create_app(settings, service))


@pytest.fixture()
def hub(settings):
    """Both catalogs (generic `default` and `arka`), each with its own store file under the test's data dir."""
    from app.catalog.hub import CatalogHub

    return CatalogHub.default_set(settings)


@pytest.fixture()
def hclient(settings, hub) -> TestClient:
    return TestClient(create_app(settings, hub=hub))


ACME_SLUG = "acme"
ACME_ID = "urn:acme:catalog:widgets:2.0.0"


def build_hub3(settings):
    """`default`, `arka` and a synthetic third catalogue with its own id, built here (nothing about it is known to the service)."""
    from app.catalog.config import CatalogConfig
    from app.catalog.hub import CatalogHub
    from app.catalogs import arka

    acme = CatalogConfig(
        slug=ACME_SLUG, catalog_id=ACME_ID, catalog_title="Acme widgets", catalog_description="A catalogue made up for the tests.",
        catalog_version="2.0.0",
    )
    return CatalogHub({
        "default": CatalogService.default(settings),
        arka.SLUG: CatalogService.for_config(arka.config(), settings.data_dir),
        ACME_SLUG: CatalogService.for_config(acme, settings.data_dir),
    })


@pytest.fixture()
def hub3(settings):
    return build_hub3(settings)


@pytest.fixture()
def client3(settings, hub3) -> TestClient:
    return TestClient(create_app(settings, hub=hub3))


def restart3(settings):
    """A fresh process-equivalent over the same data directory."""
    hub = build_hub3(settings)
    return hub, TestClient(create_app(settings, hub=hub))
