import json
from unittest.mock import Mock

from fastapi.testclient import TestClient
from google.api_core.exceptions import NotFound, PreconditionFailed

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
        blob = Mock(name=name)
        blob.name = name

        def download():
            if name not in self.objects:
                raise NotFound(name)
            blob.generation, blob.metadata, data = self.objects[name]
            return data

        def upload(data, *, if_generation_match, content_type):
            actual = self.objects[name][0] if name in self.objects else 0
            if actual != if_generation_match:
                raise PreconditionFailed(name)
            self.objects[name] = (actual + 1, blob.metadata, data)

        blob.download_as_bytes.side_effect = download
        blob.upload_from_string.side_effect = upload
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
        assert "Look at the stamp." in second.get(version + "/screenplay").text
        response = second.post(version + "/episodes/1/video-prompts", json={},
                               headers={"Accept": "application/vnd.drama.run+json"})
        assert response.status_code == 202
        video = response.json()["id"]
    with TestClient(create_app()) as third:
        assert third.get("/video-runs/" + video).json()["status"] == "done"
        assert third.get("/video-runs/" + video + "/result").json()["pack"]["version"] == 1
        assert third.get(version + "/video-runs").json()[0]["id"] == video
        assert third.post(f"/projects/{project}/runs", json={"base_version": 1}).status_code == 201


def test_concurrent_updates_preserve_both_runs_and_history():
    bucket = Bucket()
    first, second = CloudStore(bucket), CloudStore(bucket)
    project = first.add({"filename": "test.txt", "passages": []}, Settings())
    attempts = []

    def concurrent(db):
        attempts.append(1)
        if len(attempts) == 1:
            Harness(second).start(project, RunRequest(base_version=0), "studio")
        db.execute("UPDATE projects SET book=json_set(book,'$.filename','updated.txt') WHERE id=?", (project,))

    first.update(concurrent, project=project)
    assert len(attempts) == 2
    other = Harness(first).start(project, RunRequest(base_version=0), "studio")
    rows = second.history()
    assert len(rows) == 2 and rows[0]["id"] == other["id"]
    assert all(row["title"] == "updated.txt" for row in rows)


def test_stalled_studio_run_resumes_on_another_instance(monkeypatch):
    from backend.activity import progress
    from backend.book import read_book
    from backend.demo import EXAMPLES, MAGI
    from backend.store import encode

    bucket = Bucket()
    store = CloudStore(bucket)
    source = EXAMPLES / "the-gift-of-the-magi.pdf"
    recording = json.loads((MAGI / "demo" / "magi-session.json").read_text())
    project = store.add(read_book(source.read_bytes(), source.name), Settings(**recording["settings"]))
    run = Harness(store).start(project, RunRequest(base_version=0, instruction=recording["instruction"]), "studio")["id"]
    def age(db):
        state = store.run(db, run)
        state["started_at"] = "2020-01-01T00:00:00+00:00"
        db.execute("UPDATE runs SET state=? WHERE id=?", (encode(state), run))
    store.update(age, run=run)
    monkeypatch.setenv("DRAMA_GCS_BUCKET", "test")
    monkeypatch.setattr("google.cloud.storage.Client", lambda: Mock(bucket=lambda _: bucket))
    def replay(packet):
        return json.dumps(recording["actions"][packet["turn"]])

    with TestClient(create_app(model=replay)) as client:
        response = client.post(f"/runs/{run}/retry")
        assert response.status_code == 202
        new = response.json()["id"]
        assert new.startswith(project + "-") and new != run
        assert progress(CloudStore(bucket), new)["status"] == "done"
        assert client.get(f"/runs/{run}/activity").json()["continued_as"] == new
        assert client.post(f"/runs/{run}/retry").status_code == 409
