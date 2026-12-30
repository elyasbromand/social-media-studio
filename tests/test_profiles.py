import socket
import sqlite3
from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi.testclient import TestClient

from studio import ingest, posts, profiles
from studio.generate import draft_text
from studio.main import create_app
from studio.profiles import ProfileViolation, validate_candidate


@pytest.mark.parametrize(("platform", "prefix", "limit"), [
    ("x", "", 280),
    ("linkedin", "Takeaway — ", 1200),
    ("telegram", "From the blog — ", 1000),
])
def test_unicode_length_boundary(platform, prefix, limit):
    text = prefix + "🙂" * (limit - len(prefix))
    assert validate_candidate(platform, f"  {text}\n") == text
    with pytest.raises(ProfileViolation) as error:
        validate_candidate(platform, text + "🙂")
    assert error.value.detail == {
        "platform": platform, "rule": "length", "limit": limit, "actual": limit + 1
    }


@pytest.mark.parametrize(("platform", "prefix", "limit"), [
    ("x", "", 2),
    ("linkedin", "Takeaway ", 3),
    ("telegram", "From the blog ", 2),
])
def test_hashtag_boundary(platform, prefix, limit):
    text = prefix + " ".join(["#é_1"] * limit)
    assert validate_candidate(platform, text) == text
    with pytest.raises(ProfileViolation) as error:
        validate_candidate(platform, text + " #三")
    assert error.value.detail["rule"] == "hashtag_count"


@pytest.mark.parametrize(("platform", "text", "rule"), [
    ("x", "  ", "nonblank"),
    ("x", "Line one\u2028Line two", "line_count"),
    ("x", "Good!!", "repeated_exclamation"),
    ("linkedin", "Takeaways", "prefix"),
    ("linkedin", "Takeaway: Good!", "exclamation_count"),
    ("telegram", "From the blogger", "prefix"),
    ("telegram", "From the blog: ÉCOLE", "all_caps_word"),
])
def test_tone_rules(platform, text, rule):
    with pytest.raises(ProfileViolation) as error:
        validate_candidate(platform, text)
    assert error.value.detail["rule"] == rule


@pytest.mark.parametrize("word", ["ÉCOLE", "E\u0301COLE", "Q\u0301COLE"])
def test_telegram_accented_uppercase(monkeypatch, tmp_path, word):
    monkeypatch.setenv("STUDIO_PROFILES", "telegram")
    with TestClient(create_app(tmp_path / "studio.sqlite3")) as client:
        post = client.post("/posts", json={"markdown": f"Visit {word} today."}).json()
        route = f"/posts/{post['id']}"
        candidate = {"platform": "telegram", "text": f"From the blog — {word}"}
        response = client.post(route + "/variants", json=candidate)
        assert response.status_code == 422
        assert response.json()["detail"] == {
            "platform": "telegram", "rule": "all_caps_word", "limit": 4, "actual": word
        }
        assert client.get(route).json() == post
        [draft] = client.post(route + "/generate").json()
        assert draft["text"] == f"From the blog — Visit {word.capitalize()} today."


def test_combining_marks_count_for_length_but_are_not_letters():
    prefix = "From the blog E\u0301COL "
    text = prefix.ljust(1000, "a")
    assert validate_candidate("telegram", text) == text
    with pytest.raises(ProfileViolation) as error:
        validate_candidate("telegram", text + "a")
    assert error.value.detail["actual"] == 1001


@pytest.mark.parametrize("platform", ["x", "linkedin", "telegram"])
def test_drafts_omit_bare_urls_and_keep_link_labels(platform):
    url = "https://example.org/guide#setup"
    text = draft_text(platform, f"See the [guide]({url}) for details. {url}")
    assert text.endswith("See the guide for details.")


def test_profile_configuration(monkeypatch, tmp_path):
    monkeypatch.setattr(profiles, "PROJECT_ROOT", tmp_path)
    monkeypatch.delenv("STUDIO_PROFILES", raising=False)
    assert profiles.configured_profiles() == ("x", "linkedin")
    (tmp_path / ".env").write_text("STUDIO_PROFILES=telegram,x\n", encoding="utf-8")
    assert profiles.configured_profiles() == ("telegram", "x")
    monkeypatch.setenv("STUDIO_PROFILES", "x, linkedin, x")
    assert profiles.configured_profiles() == ("x", "linkedin")
    monkeypatch.setenv("STUDIO_PROFILES", "unknown")
    with pytest.raises(ValueError, match="STUDIO_PROFILES"):
        profiles.configured_profiles()


@pytest.mark.parametrize("imported", [False, True])
def test_generation_reads_saved_content_offline(monkeypatch, tmp_path, imported):
    monkeypatch.setenv("STUDIO_PROFILES", "x,linkedin,telegram")
    source = "Smaller images speed up page loads! ÉCOLE #one #two ##three. " * 80
    calls = []

    async def load(url):
        calls.append(url)
        return source

    async def unavailable(*args, **kwargs):
        pytest.fail("Generation must use the saved article")

    monkeypatch.setattr(ingest, "import_article", load if imported else unavailable)
    path = tmp_path / "studio.sqlite3"
    with TestClient(create_app(path)) as client:
        body = {"url": "https://blog.example/article"} if imported else {"markdown": source}
        post = client.post("/posts", json=body).json()

    def block_network(*args, **kwargs):
        pytest.fail("Unexpected network access")

    monkeypatch.setattr(ingest, "import_article", unavailable)
    with TestClient(create_app(path)) as client:
        monkeypatch.setattr(socket, "getaddrinfo", block_network)
        monkeypatch.setattr(socket.socket, "connect", block_network)
        route = f"/posts/{post['id']}"
        assert client.get(route).json() == post
        response = client.post(route + "/generate")
        assert response.status_code == 200
        drafts = response.json()
        assert [draft["platform"] for draft in drafts] == ["x", "linkedin", "telegram"]
        assert len({draft["text"] for draft in drafts}) == 3
        for draft in drafts:
            assert "Smaller images speed up page loads" in draft["text"]
            assert validate_candidate(draft["platform"], draft["text"]) == draft["text"]
            assert (draft["revision"], draft["status"]) == (1, "draft")
        assert client.post(route + "/generate").json() == drafts
        assert client.get(route).json() == {**post, "variants": drafts}
    assert len(calls) == int(imported)


def test_manual_candidate_and_reviewed_variant_survive_generation(monkeypatch, tmp_path):
    monkeypatch.setenv("STUDIO_PROFILES", "x,linkedin")
    path = tmp_path / "studio.sqlite3"
    candidate = {"platform": "x", "text": "Try this #one #two #three"}
    with TestClient(create_app(path)) as client:
        post = client.post("/posts", json={"markdown": "# Saved article"}).json()
        route = f"/posts/{post['id']}"
        endpoint = route + "/variants"
        expected_detail = {"platform": "x", "rule": "hashtag_count", "limit": 2, "actual": 3}
        invalid = client.post(endpoint, json=candidate)
        assert (invalid.status_code, invalid.json()) == (422, {"detail": expected_detail})
        assert client.get(route).json() == post
        response = client.post(endpoint, json={"platform": "x", "text": "  Reviewed text  "})
        assert response.status_code == 201
        variant = response.json()
        assert variant["text"] == "Reviewed text"
        with sqlite3.connect(path) as conn:
            conn.execute("UPDATE variants SET revision=2, status='approved' WHERE id=?", (variant["id"],))
        assert client.post(endpoint, json=candidate).status_code == 422
        assert client.post(endpoint, json={"platform": "x", "text": "Replacement"}).status_code == 409
        drafts = client.post(route + "/generate").json()
        assert [draft["platform"] for draft in drafts] == ["x", "linkedin"]
        assert drafts[0] == {**variant, "revision": 2, "status": "approved"}
        assert client.get(route).json()["variants"] == drafts
        assert client.post("/posts/0/generate").status_code == 404
        assert client.post("/posts/0/variants", json=candidate).status_code == 404
    with sqlite3.connect(path) as conn:
        assert conn.execute("SELECT count(*) FROM variants").fetchone() == (2,)


@pytest.mark.parametrize("source", [
    "# Faster pages\nCompressing images reduced page load time.",
    "Faster pages\n\nCompressing images reduced page load time.",
])
def test_generation_uses_title_and_body_differently(monkeypatch, tmp_path, source):
    monkeypatch.setenv("STUDIO_PROFILES", "x,linkedin")
    with TestClient(create_app(tmp_path / "studio.sqlite3")) as client:
        post = client.post("/posts", json={"markdown": source}).json()
        x, linkedin = client.post(f"/posts/{post['id']}/generate").json()
        assert x["text"] == "Quick read — Compressing images reduced page load time."
        assert linkedin["text"] == "Takeaway — Faster pages\n\nCompressing images reduced page load time."


def test_invalid_generated_candidate_rolls_back_batch(monkeypatch, tmp_path):
    monkeypatch.setenv("STUDIO_PROFILES", "x,linkedin")
    monkeypatch.setattr(posts, "draft_text", lambda platform, markdown: markdown)
    path = tmp_path / "studio.sqlite3"
    with TestClient(create_app(path)) as client:
        post = client.post("/posts", json={"markdown": "Stored sentence."}).json()
        route = f"/posts/{post['id']}"
        failure = client.post(route + "/generate")
        assert failure.status_code == 422
        assert failure.json()["detail"]["rule"] == "prefix"
        assert client.get(route).json() == post


def test_concurrent_generation_survives_restart(monkeypatch, tmp_path):
    path = tmp_path / "studio.sqlite3"
    monkeypatch.setenv("STUDIO_PROFILES", "x,linkedin")
    with TestClient(create_app(path)) as client:
        source = "# Faster pages\nCompressing images\nreduced load time. Measure again."
        post = client.post("/posts", json={"markdown": source}).json()
        route = f"/posts/{post['id']}"
        with ThreadPoolExecutor(max_workers=4) as pool:
            responses = list(pool.map(client.post, [route + "/generate"] * 4))
        drafts = responses[0].json()
        assert all(r.status_code == 200 and r.json() == drafts for r in responses)
        assert drafts[0]["text"] == "Quick read — Compressing images reduced load time."
        assert "images reduced" in drafts[1]["text"]
    monkeypatch.setenv("STUDIO_PROFILES", "x,linkedin,telegram")
    with TestClient(create_app(path)) as client:
        assert client.get(route).json()["variants"] == drafts
        expanded = client.post(route + "/generate").json()
        assert expanded[:2] == drafts
        assert expanded[2]["platform"] == "telegram"
        assert client.get(route).json()["variants"] == expanded


def test_empty_image_cannot_create_placeholder_drafts(monkeypatch, tmp_path):
    monkeypatch.setenv("STUDIO_PROFILES", "x,linkedin")
    with TestClient(create_app(tmp_path / "studio.sqlite3")) as client:
        post = client.post("/posts", json={"markdown": "![](image.png)"}).json()
        route = f"/posts/{post['id']}"
        response = client.post(route + "/generate")
        assert response.status_code == 422
        assert response.json()["detail"]["rule"] == "nonblank"
        assert client.get(route).json() == post
