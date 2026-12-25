import shutil
from pathlib import Path

import pytest
from app.config import Settings, load_settings
from app.main import create_app
from app.services import EntropyAIService
from fastapi.testclient import TestClient

REPO_ROOT = Path(__file__).resolve().parents[2]


def copy_data(dest: Path) -> Path:
    for name in ("workflows", "fixtures", "snapshots"):
        shutil.copytree(REPO_ROOT / "data" / name, dest / name)
    (dest / "workflows" / "created").mkdir(parents=True, exist_ok=True)
    return dest


@pytest.fixture
def settings(tmp_path) -> Settings:
    data = copy_data(tmp_path / "data")
    return load_settings(
        database_url=f"sqlite:///{tmp_path / 'test.db'}",
        data_dir=data,
    )


@pytest.fixture
def service(settings) -> EntropyAIService:
    return EntropyAIService(settings)


@pytest.fixture
def client(settings):
    app = create_app(settings)
    with TestClient(app) as test_client:
        yield test_client
