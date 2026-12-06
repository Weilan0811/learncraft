import json
import socket

import httpx
import pytest
from openai import APIConnectionError, OpenAI
from pydantic import ValidationError

from app.schemas.specs import LectureSpec
from app.services.image_generation_service import APIMartImageGenerationError, APIMartImageGenerationService
from app.services.llm.openai_compatible import OpenAICompatibleLLMService, BailianLLMService
from app.services.llm.base import LLMRequestError
from app.services.storage_service import LocalStorageService
from tests.generated_examples import generated_state


def test_structured_parser_reads_actual_generated_spec():
    spec = generated_state("lecture").content_spec
    parsed = OpenAICompatibleLLMService._parse_content(spec.model_dump_json(), LectureSpec)
    assert parsed == spec
    assert OpenAICompatibleLLMService._parse_content(f"```json\n{spec.model_dump_json()}\n```", LectureSpec) == spec


def test_structured_parser_rejects_actual_invalid_input():
    with pytest.raises(json.JSONDecodeError):
        OpenAICompatibleLLMService._parse_content("not-json", LectureSpec)
    with pytest.raises(ValidationError):
        OpenAICompatibleLLMService._parse_content('{"id":"missing-title"}', LectureSpec)


def test_llm_reports_real_connection_failure():
    with socket.socket() as reserved:
        reserved.bind(("127.0.0.1", 0))
        port = reserved.getsockname()[1]
        with OpenAI(api_key="unavailable", base_url=f"http://127.0.0.1:{port}", timeout=1,
                    max_retries=0, http_client=httpx.Client(timeout=1, trust_env=False)) as client:
            service = BailianLLMService(api_key="unavailable", model="qwen3.5-flash", client=client,
                                        timeout_seconds=1, max_retries=0)
            with pytest.raises(LLMRequestError, match="request failed after retries") as failure:
                service.generate_structured("解释事务", LectureSpec)
            assert isinstance(failure.value.__cause__, APIConnectionError)
            assert isinstance(failure.value.__cause__.__cause__, (httpx.ConnectError, httpx.ConnectTimeout))


def test_image_service_rejects_empty_prompt_before_network_call(tmp_path):
    with httpx.Client(timeout=1) as client:
        service = APIMartImageGenerationService(api_key="unavailable", client=client,
                    storage_service=LocalStorageService(storage_root=tmp_path))
        with pytest.raises(APIMartImageGenerationError, match="Image prompt is empty"):
            service.generate_image("转账", " ")
    assert not (tmp_path / "manifest.json").exists()


def test_image_prompt_preserves_illustration_contract():
    prompt = APIMartImageGenerationService._build_prompt("转出和转入一起提交", "16:9")
    assert "low-density teaching illustration" in prompt
    assert "No infographic" in prompt
