import socket

import httpx
import pytest

from app.services.storage_service import LocalStorageService
from app.services.tts_service import BailianTTSService, TTSGenerationError


def test_tts_rejects_empty_text_without_creating_audio(tmp_path):
    with httpx.Client(timeout=1) as client:
        service = BailianTTSService(api_key="unavailable", client=client, max_retries=0,
                                   storage_service=LocalStorageService(storage_root=tmp_path))
        with pytest.raises(TTSGenerationError, match="text is empty"):
            service.synthesize(text=" ", voice="Ethan", asset_id="empty")
    assert not (tmp_path / "manifest.json").exists()


def test_tts_reports_real_connection_failure_without_audio(tmp_path):
    with socket.socket() as reserved:
        reserved.bind(("127.0.0.1", 0))
        port = reserved.getsockname()[1]
        with httpx.Client(timeout=1, trust_env=False) as client:
            service = BailianTTSService(api_key="unavailable", base_url=f"http://127.0.0.1:{port}",
                                       client=client, max_retries=0,
                                       storage_service=LocalStorageService(storage_root=tmp_path))
            with pytest.raises(TTSGenerationError, match="request failed"):
                service.synthesize(text="事务中的操作一起提交。", voice="Ethan", asset_id="failure")
    assert not (tmp_path / "manifest.json").exists()
