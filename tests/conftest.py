import sys
import pytest

if sys.platform == "win32":
    import pywin32_bootstrap

from continuum_m1.archive import Archive


@pytest.fixture
def store(tmp_path):
    db = Archive(tmp_path / "test.sqlite")
    try:
        yield db
    finally:
        db.close()


@pytest.fixture
def pid(store):
    return store.create_project("隔离验收项目")
