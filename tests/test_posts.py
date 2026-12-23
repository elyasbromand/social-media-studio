import pytest
from fastapi.testclient import TestClient

from studio import db
from studio.main import create_app
from studio.seed import SAMPLE_MARKDOWN, seed_sample


def test_markdown_round_trips_after_reopening_database(tmp_path):
    path = tmp_path / "data" / "studio.sqlite3"
    markdown = "  # Load time\r\n\r\n- Résumé 🚀\r\n  "
    app = create_app(path)
    assert not path.parent.exists()
    with TestClient(app) as client:
        assert client.get("/docs").status_code == 200
        response = client.post("/posts", json={"markdown": markdown})
        assert response.status_code == 201
        post = response.json()
        assert post == {"id": post["id"], "markdown": markdown}

    with TestClient(create_app(path)) as client:
        response = client.get(f"/posts/{post['id']}")
        assert response.status_code == 200
        assert response.json() == post
        assert client.get(f"/posts/{post['id'] + 1}").status_code == 404


@pytest.mark.parametrize(
    "body",
    [
        {},
        {"markdown": ""},
        {"markdown": " \r\n\t "},
        {"markdown": 123},
        {"markdown": "Valid", "url": "https://example.com"},
    ],
)
def test_invalid_markdown_is_rejected(tmp_path, body):
    with TestClient(create_app(tmp_path / "studio.sqlite3")) as client:
        assert client.post("/posts", json=body).status_code == 422
        assert client.get("/posts/1").status_code == 404


def test_seed_reuses_only_the_sample_id(tmp_path):
    path = tmp_path / "studio.sqlite3"
    with TestClient(create_app(path)) as client:
        response = client.post("/posts", json={"markdown": SAMPLE_MARKDOWN})
        assert response.status_code == 201
        first_id = response.json()["id"]
        sample_id = seed_sample(path)
        assert seed_sample(path) == sample_id
        assert client.get(f"/posts/{sample_id + 1}").status_code == 404
        response = client.get(f"/posts/{sample_id}")
        assert response.json() == {"id": sample_id, "markdown": SAMPLE_MARKDOWN}
        response = client.post("/posts", json={"markdown": SAMPLE_MARKDOWN})
        assert response.status_code == 201
        assert len({first_id, sample_id, response.json()["id"]}) == 3


def test_seed_and_api_share_project_relative_settings(tmp_path, monkeypatch):
    root = tmp_path / "project"
    root.mkdir()
    monkeypatch.setattr(db, "PROJECT_ROOT", root)
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("STUDIO_DB_PATH", raising=False)
    assert db.resolve_db_path() == root / "data" / "studio.sqlite3"
    (root / ".env").write_text("STUDIO_DB_PATH=from-env/studio.sqlite3\n")
    assert db.resolve_db_path() == root / "from-env" / "studio.sqlite3"
    monkeypatch.setenv("STUDIO_DB_PATH", "override/studio.sqlite3")
    assert db.resolve_db_path() == root / "override" / "studio.sqlite3"
    sample_id = seed_sample()
    with TestClient(create_app()) as client:
        response = client.get(f"/posts/{sample_id}")
        assert response.json() == {"id": sample_id, "markdown": SAMPLE_MARKDOWN}
    assert not (root / "from-env").exists()
