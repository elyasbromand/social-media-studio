import sqlite3
from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi.testclient import TestClient

from studio.main import create_app


@pytest.fixture
def campaign(tmp_path, monkeypatch):
    monkeypatch.setenv("STUDIO_PROFILES", "x,linkedin")
    path = tmp_path / "review.sqlite3"
    with TestClient(create_app(path)) as client:
        post = client.post("/posts", json={"markdown": "# Speed\nCompress images."}).json()
        route = f"/posts/{post['id']}"
        x, linkedin = client.post(route + "/generate").json()
        yield client, route, x, linkedin, path


def test_review_and_revise(campaign):
    client, route, x, linkedin, path = campaign
    first = f"/variants/{x['id']}"
    second = f"/variants/{linkedin['id']}"
    approved = client.post(first + "/approve?revision=1").json()
    assert approved == {**x, "status": "approved"}
    assert client.patch(first, json={"text": " " + x["text"]}).json() == approved
    rejected = client.post(second + "/reject").json()
    assert rejected == {**linkedin, "status": "rejected"}
    assert client.post(route + "/generate").json() == [approved, rejected]

    edited = client.patch(first, json={"text": "  Smaller files.  "}).json()
    assert edited == {**x, "text": "Smaller files.", "revision": 2}
    assert client.post(first + "/approve?revision=1").status_code == 409
    assert client.post(first + "/reject?revision=1").status_code == 409
    revised = client.patch(second, json={"text": "Takeaway — Compress images."}).json()
    assert revised == {**linkedin, "text": "Takeaway — Compress images.", "revision": 2}
    with TestClient(create_app(path)) as reopened:
        assert reopened.get(route).json()["variants"] == [edited, revised]
        assert reopened.post(first + "/approve?revision=2").json()["status"] == "approved"


def test_failed_edits_are_atomic(campaign):
    client, route, x, linkedin, _ = campaign
    target = f"/variants/{x['id']}"
    client.post(target + "/approve")
    original = client.get(route).json()
    for field in ("status", "revision", "platform", "id"):
        response = client.patch(target, json={"text": "Replacement", field: "approved"})
        assert response.status_code == 422
    for body in ({}, {"text": None}, {"text": " "}, {"text": "x" * 281}):
        assert client.patch(target, json=body).status_code == 422
    invalid = client.patch(target, json={"text": "Try #one #two #three"})
    assert invalid.status_code == 422
    assert invalid.json()["detail"] == {
        "platform": "x", "rule": "hashtag_count", "limit": 2, "actual": 3
    }
    result = client.patch(f"/variants/{linkedin['id']}", json={"text": "No prefix"})
    assert result.status_code == 422
    assert result.json()["detail"]["rule"] == "prefix"
    assert client.get(route).json() == original


@pytest.mark.parametrize("state", ["draft", "approved", "rejected", "published"])
def test_transition_guards(campaign, state):
    client, route, x, _, path = campaign
    target = f"/variants/{x['id']}"
    # Publishing belongs to the delivery step. Seed the starting state directly.
    with sqlite3.connect(path) as db:
        db.execute("UPDATE variants SET status=? WHERE id=?", (state, x["id"]))
    if state != "draft":
        for action in ("approve", "reject"):
            assert client.post(f"{target}/{action}").status_code == 409
    if state != "published":
        assert client.post(target + "/reopen").status_code == 409
        assert client.get(route).json()["variants"][0] == {**x, "status": state}
    else:
        assert client.patch(target, json={"text": "Replacement"}).status_code == 409
        reopened = client.post(target + "/reopen").json()
        assert reopened == {**x, "revision": 2}
        assert client.post(target + "/reopen").status_code == 409
        assert client.post(target + "/approve").json() == {**reopened, "status": "approved"}


def test_competing_decisions(campaign):
    client, route, x, _, _ = campaign
    urls = [f"/variants/{x['id']}/{action}" for action in ("approve", "reject")]
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(client.post, urls))
    assert sorted(r.status_code for r in results) == [200, 409]
    winner = next(r.json() for r in results if r.status_code == 200)
    assert client.get(route).json()["variants"][0] == winner


def test_missing_variant(campaign):
    client, *_ = campaign
    assert client.patch("/variants/0", json={"text": "New"}).status_code == 404
    for action in ("approve", "reject", "reopen"):
        assert client.post(f"/variants/0/{action}").status_code == 404
    assert client.post(f"/variants/{2**63}/approve").status_code == 422
