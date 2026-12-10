import json
from unittest.mock import Mock

from fastapi.testclient import TestClient
from google.api_core.exceptions import NotFound, PreconditionFailed
from google.cloud.storage import Blob, Bucket as StorageBucket

from backend.api import create_app
from backend.cloud_store import CloudStore
from backend.harness import Harness
from backend.models import RunRequest, Settings
from test_production import ferry_model, publish_ferry


class Bucket:
    """In-memory GCS objects with generation preconditions and independent handles."""
    def __init__(self):
        self.objects = {}

    def blob(self, name):
        blob = Blob(name, StorageBucket(None, "test"))

        def download():
            if name not in self.objects:
                raise NotFound(name)
            generation, metadata, data = self.objects[name]
            blob._set_properties({"generation": generation, "metadata": metadata})
            return data

        def upload(data, *, if_generation_match, content_type):
            actual = self.objects[name][0] if name in self.objects else 0
            if actual != if_generation_match:
                raise PreconditionFailed(name)
            self.objects[name] = (actual + 1, blob.metadata, data)

        blob.download_as_bytes = download
        blob.upload_from_string = upload
        return blob

    def get_blob(self, name):
        if name not in self.objects:
            return None
        blob = self.blob(name)
        blob.metadata = self.objects[name][1]
        return blob

    def list_blobs(self, prefix):
        for name, (_, metadata, _) in self.objects.items():
            if name.startswith(prefix):
                blob = self.blob(name)
                blob.metadata = metadata
                yield blob


def test_video_and_revision_use_published_version_on_fresh_instances(monkeypatch):
    bucket = Bucket()
    monkeypatch.setenv("DRAMA_GCS_BUCKET", "test")
    monkeypatch.setattr("google.cloud.storage.Client", lambda: Mock(bucket=lambda _: bucket))
    with TestClient(create_app()) as first:
        project = publish_ferry(first)
    version = f"/projects/{project}/versions/1"
    with TestClient(create_app(model=lambda packet: json.dumps(ferry_model(packet)))) as second:
        assert second.get(version + "/screenplay").status_code == 404
        second.cookies.update(first.cookies)
        assert "Look at the stamp." in second.get(version + "/screenplay").text
        response = second.post(version + "/episodes/1/video-prompts", json={},
                               headers={"Accept": "application/vnd.drama.run+json"})
        assert response.status_code == 202
        video = response.json()["id"]
    with TestClient(create_app()) as third:
        assert third.get("/video-runs/" + video).status_code == 404
        third.cookies.update(first.cookies)
        assert third.get("/video-runs/" + video).json()["status"] == "done"
        assert third.get("/video-runs/" + video + "/result").json()["pack"]["version"] == 1
        assert third.get(version + "/video-runs").json()[0]["id"] == video
        assert third.post(f"/projects/{project}/runs", json={"base_version": 1}).status_code == 201


def test_concurrent_updates_preserve_both_runs_and_history():
    bucket = Bucket()
    first, second = CloudStore(bucket), CloudStore(bucket)
    project = first.add({"filename": "test.txt", "passages": []}, Settings(), owner="visitor-a")
    attempts = []

    def concurrent(db):
        attempts.append(1)
        if len(attempts) == 1:
            Harness(second).start(project, RunRequest(base_version=0), "studio")
        db.execute("UPDATE projects SET book=json_set(book,'$.filename','updated.txt') WHERE id=?", (project,))

    first.update(concurrent, project=project)
    assert len(attempts) == 2
    other = Harness(first).start(project, RunRequest(base_version=0), "studio")
    assert second.history("visitor-b") == []
    rows = second.history("visitor-a")
    assert len(rows) == 2 and rows[0]["id"] == other["id"]
    assert all(row["title"] == "updated.txt" for row in rows)


def test_stalled_studio_run_resumes_on_another_instance(monkeypatch):
    from backend.activity import progress
    from backend.demo import MAGI, MAGI_SOURCE
    from backend.store import encode

    bucket = Bucket()
    store = CloudStore(bucket)
    source = MAGI_SOURCE
    recording = json.loads((MAGI / "demo" / "magi-session.json").read_text())
    monkeypatch.setenv("DRAMA_GCS_BUCKET", "test")
    monkeypatch.setattr("google.cloud.storage.Client", lambda: Mock(bucket=lambda _: bucket))
    with TestClient(create_app()) as browser:
        project = browser.post("/projects", files={"file": (source.name, source.read_bytes())},
                               data=recording["settings"]).json()["id"]
    run = Harness(store).start(project, RunRequest(base_version=0, instruction=recording["instruction"]), "studio")["id"]
    def age(db):
        state = store.run(db, run)
        state["started_at"] = "2020-01-01T00:00:00+00:00"
        db.execute("UPDATE runs SET state=? WHERE id=?", (encode(state), run))
    store.update(age, run=run)
    def replay(packet):
        return json.dumps(recording["actions"][packet["turn"]])

    with TestClient(create_app(model=replay)) as client:
        client.cookies.update(browser.cookies)
        response = client.post(f"/runs/{run}/retry")
        assert response.status_code == 202
        new = response.json()["id"]
        assert new.startswith(project + "-") and new != run
        assert progress(CloudStore(bucket), new)["status"] == "done"
        assert client.get(f"/runs/{run}/activity").json()["continued_as"] == new
        assert client.post(f"/runs/{run}/retry").status_code == 409


def test_private_history_and_old_links_on_both_backends(tmp_path, monkeypatch):
    from backend.book import Problem
    from backend.store import Store

    def offline_model(_):
        raise Problem("Offline test run", 503)

    bucket = Bucket()
    monkeypatch.setenv("DRAMA_GCS_BUCKET", "test")
    monkeypatch.setattr("google.cloud.storage.Client", lambda: Mock(bucket=lambda _: bucket))
    db_path = tmp_path / "history.sqlite"
    for path, store in [(db_path, Store(db_path)), (None, CloudStore(bucket))]:
        old_project = store.add({"filename": "old.txt", "passages": []}, Settings())
        old_run = Harness(store).start(old_project, RunRequest(base_version=0), "studio")["id"]
        app = create_app(path, model=offline_model)
        with TestClient(app, base_url="https://studio.test") as first, TestClient(app, base_url="https://studio.test") as second:
            cookie_header = first.get("/").headers["set-cookie"]
            assert all(flag in cookie_header for flag in ("HttpOnly", "Secure", "SameSite=lax"))
            assert first.get("/studio/history").json() == []
            assert first.get(f"/projects/{old_project}").status_code == 404
            assert first.get(f"/runs/{old_run}/activity").status_code == 404

            def upload(client, filename):
                response = client.post("/screenplay/upload", headers={"Accept": "application/vnd.drama.run+json"},
                                       files={"file": (filename, b"A boy catches the mitten as the ferry leaves the dock.")})
                assert response.status_code == 202
                return response.json()

            a = upload(first, "first.txt")
            assert second.get("/studio/history").json() == []
            b = upload(second, "second.txt")
            for client, own, other in [(first, a, b), (second, b, a)]:
                assert [item["id"] for item in client.get("/studio/history").json()] == [own["id"]]
                assert client.get(f"/runs/{own['id']}/activity").status_code == 200
                assert client.get(f"/runs/{other['id']}/activity").status_code == 404
                assert client.post(f"/runs/{other['id']}/retry").status_code == 404
                assert client.get(f"/projects/{other['project']}/passages/P001").status_code == 404
                assert client.get("/studio-assets/magi-workflow.json").status_code == 200

            first.cookies.clear()
            assert first.get("/studio/history").json() == []
            assert first.get(f"/projects/{a['project']}").status_code == 404
