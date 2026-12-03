import json
import zipfile
from concurrent.futures import ThreadPoolExecutor
from io import BytesIO
from pathlib import Path
from uuid import uuid4

from fastapi.testclient import TestClient

from app.main import app
from app.schemas.export import ExportRequest
from app.schemas.render import LectureRenderModel, SlidePageModel, SlideRenderModel
from app.services.storage_service import LocalStorageService
from app.workflows.routers import get_exporter


client = TestClient(app)


def wait_for_completed_task(task_id: str) -> None:
    response = client.get(f"/api/content-generation/tasks/{task_id}")
    assert response.status_code == 200
    assert response.json()["status"] == "completed"


def storage_test_root() -> Path:
    root = Path("storage") / "test_assets" / uuid4().hex
    root.mkdir(parents=True, exist_ok=True)
    return root


def test_local_storage_saves_bytes_and_manifest_record() -> None:
    storage_root = storage_test_root()
    storage = LocalStorageService(storage_root=storage_root, public_base_url="/api/assets")

    record = storage.save_bytes(
        asset_id="asset_one",
        filename="one.txt",
        content=b"hello asset",
        content_type="text/plain",
        kind="image_assets",
        metadata={"source": "test"},
    )

    assert record.url == "/api/assets/asset_one/download"
    assert record.byte_size == 11
    assert record.metadata == {"source": "test"}
    assert (storage_root / "files" / "asset_one.txt").read_bytes() == b"hello asset"

    manifest = json.loads((storage_root / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["assets"]["asset_one"]["filename"] == "one.txt"
    assert manifest["assets"]["asset_one"]["content_type"] == "text/plain"


def test_local_storage_preserves_distinct_manifest_records() -> None:
    storage_root = storage_test_root()
    storage = LocalStorageService(storage_root=storage_root, public_base_url="/api/assets")

    storage.save_bytes("asset_one", "one.txt", b"one", "text/plain", "image_assets")
    storage.save_bytes("asset_two", "two.txt", b"two", "text/plain", "image_assets")

    manifest = json.loads((storage_root / "manifest.json").read_text(encoding="utf-8"))
    assert sorted(manifest["assets"]) == ["asset_one", "asset_two"]


def test_local_storage_preserves_manifest_records_across_concurrent_instances() -> None:
    storage_root = storage_test_root()

    def save_asset(index: int) -> str:
        asset_id = f"asset_{index}"
        LocalStorageService(storage_root=storage_root, public_base_url="/api/assets").save_bytes(
            asset_id,
            f"{asset_id}.txt",
            f"content {index}".encode("utf-8"),
            "text/plain",
            "image",
        )
        return asset_id

    with ThreadPoolExecutor(max_workers=4) as executor:
        asset_ids = list(executor.map(save_asset, range(8)))

    verifier = LocalStorageService(storage_root=storage_root, public_base_url="/api/assets")
    assert [verifier.get_record(asset_id).asset_id for asset_id in asset_ids] == asset_ids


def test_unknown_asset_returns_404() -> None:
    response = client.get("/api/assets/does-not-exist")

    assert response.status_code == 404










def test_get_exporter_routes_by_explicit_export_type() -> None:
    assert get_exporter("pdf").export_type == "pdf"
    assert get_exporter("slide_json").export_type == "slide_json"
    assert get_exporter("image_assets").export_type == "image_assets"


def test_exporters_persist_expected_formats() -> None:
    storage = LocalStorageService(storage_root=storage_test_root(), public_base_url="/api/assets")
    lecture_model = LectureRenderModel(title="Title")
    slide_model = SlideRenderModel(
        title="Deck",
        pages=[
            SlidePageModel(
                page={
                    "id": "slide-1",
                    "title": "Slide 1",
                    "width": 960,
                    "height": 540,
                    "theme": {
                        "backgroundColor": "#FFFFFF",
                        "themeColors": ["#2563eb"],
                        "fontColor": "#111827",
                        "fontName": "Arial",
                    },
                    "elements": [],
                }
            )
        ],
    )

    pdf = get_exporter("pdf", storage_service=storage).export("task_pdf", lecture_model, ExportRequest(export_type="pdf"))
    slide = get_exporter("slide_json", storage_service=storage).export(
        "task_slide",
        slide_model,
        ExportRequest(export_type="slide_json"),
    )

    assert storage.read_bytes(pdf.metadata["asset_id"]).startswith(b"%PDF-")
    assert json.loads(storage.read_bytes(slide.metadata["asset_id"]).decode("utf-8"))["title"] == "Deck"


def test_asset_endpoint_serves_real_stored_svg_bytes():
    storage = LocalStorageService()
    record = storage.save_bytes(f"quality_asset_{uuid4().hex[:12]}", "transaction.svg",
        b'<svg xmlns="http://www.w3.org/2000/svg"><text>Transaction</text></svg>', "image/svg+xml", "image")
    metadata = client.get(f"/api/assets/{record.asset_id}")
    assert metadata.status_code == 200
    download = client.get(record.url)
    assert download.status_code == 200
    assert download.content == storage.read_bytes(record.asset_id)
    assert download.headers["content-type"].startswith("image/svg+xml")
