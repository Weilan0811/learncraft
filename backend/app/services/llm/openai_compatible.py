import json
import random
import time
from collections.abc import Callable
from uuid import uuid4

from openai import APIConnectionError, APIError, APIStatusError, OpenAI
from openai.types.chat import ChatCompletion
from pydantic import BaseModel, ValidationError

from app.core.telemetry import record_provider_call
from app.services.llm.base import LLMGenerationError, LLMRequestError, StructuredModel
from app.services.llm.schema_contract import build_schema_instruction, build_repair_prompt, format_parse_error


class StubLLMService:
    last_usage: dict[str, object] = {}
    last_retry_count: int = 0

    def chat(self, user_message: str, system_prompt: str = "") -> str:
        raise NotImplementedError("LLM generation is intentionally stubbed in the skeleton.")

    def generate_structured(self, prompt: str, schema: type[StructuredModel]) -> StructuredModel:
        raise NotImplementedError("LLM generation is intentionally stubbed in the skeleton.")


class OpenAICompatibleLLMService:
    def __init__(
        self,
        *,
        provider_name: str,
        api_key: str,
        model: str,
        base_url: str,
        timeout_seconds: float = 60.0,
        max_retries: int = 2,
        client: OpenAI | None = None,
        include_json_response_format: bool = False,
        repair_prompt_language: str = "zh",
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        if not api_key:
            raise ValueError(f"{provider_name} API key is required for real LLM calls.")
        self.provider_name = provider_name
        self.model = model
        self.timeout_seconds = timeout_seconds
        self.max_retries = max_retries
        self.client = client or OpenAI(api_key=api_key, base_url=base_url, timeout=timeout_seconds, max_retries=0)
        self.include_json_response_format = include_json_response_format
        self.repair_prompt_language = repair_prompt_language
        self.sleep = sleep
        self.last_usage: dict[str, object] = {}
        self.last_retry_count: int = 0

    def chat(self, user_message: str, system_prompt: str = "") -> str:
        payload: dict[str, object] = {
            "model": self.model,
            "messages": [
                {"role": "system", "content": system_prompt or "You are a helpful assistant."},
                {"role": "user", "content": user_message},
            ],
        }
        if self.include_json_response_format:
            payload["response_format"] = {"type": "json_object"}
        return self._complete(payload)

    def generate_structured(self, prompt: str, schema: type[StructuredModel]) -> StructuredModel:
        content = self._chat_with_schema(prompt=prompt, schema=schema)
        try:
            return self._parse_content(content, schema)
        except (json.JSONDecodeError, ValidationError, TypeError) as exc:
            return self._repair_and_parse(content, schema, prompt, exc)

    def _repair_and_parse(self, content: str, schema: type[StructuredModel], prompt: str, validation_error: Exception) -> StructuredModel:
        repair_prompt = build_repair_prompt(content, schema, prompt, validation_error, self.repair_prompt_language)
        repaired = self._chat_with_schema(prompt=repair_prompt, schema=schema)
        try:
            return self._parse_content(repaired, schema)
        except (json.JSONDecodeError, ValidationError, TypeError) as exc:
            raise LLMGenerationError(
                f"LLM response failed schema validation after repair for {schema.__name__}: {format_parse_error(exc)}"
            ) from exc

    def _chat_with_schema(self, prompt: str, schema: type[BaseModel]) -> str:
        payload: dict[str, object] = {
            "model": self.model,
            "messages": [
                {
                    "role": "system",
                    "content": (
                        "You generate strictly valid JSON for backend services. "
                        "Return JSON only, with no Markdown fences or commentary."
                    ),
                },
                {
                    "role": "user",
                    "content": (
                        f"{prompt}\n\n"
                        "The response must validate against this JSON Schema:\n"
                        f"{build_schema_instruction(schema)}"
                    ),
                },
            ],
        }
        if self.include_json_response_format:
            payload["response_format"] = {"type": "json_object"}
        return self._complete(payload)

    def _complete(self, payload: dict[str, object]) -> str:
        last_error: Exception | None = None
        self.last_retry_count = 0
        self.last_usage = {}
        call_id = f"llm_{uuid4().hex}"
        for attempt in range(self.max_retries + 1):
            started = time.monotonic()
            metadata = {"service": "llm", "call_id": call_id, "attempt": attempt + 1,
                        "timeout_seconds": self.timeout_seconds}
            try:
                response = self.client.chat.completions.with_raw_response.create(**payload)
                completion = response.parse()
                self.last_usage = completion.usage.model_dump() if completion.usage else {}
                record_provider_call(
                    provider=self.provider_name, model=self.model, usage=self.last_usage,
                    retry_count=int(attempt > 0), duration_ms=int((time.monotonic() - started) * 1000),
                    metadata={**metadata, "status": "completed", "http_status": response.status_code,
                              "usage_available": bool(self.last_usage), "response_id": completion.id,
                              "request_id": response.headers.get("x-request-id")},
                )
                return self._extract_content(completion)
            except APIError as exc:
                last_error = exc
                status = exc.status_code if isinstance(exc, APIStatusError) else None
                retryable = isinstance(exc, APIConnectionError) or status in {408, 409, 429} or (
                    status is not None and 500 <= status < 600
                )
                record_provider_call(
                    provider=self.provider_name, model=self.model, retry_count=int(attempt > 0),
                    duration_ms=int((time.monotonic() - started) * 1000), error_type=type(exc).__name__,
                    metadata={**metadata, "status": "failed", "http_status": status, "retryable": retryable,
                              "error_message": str(exc), "usage_available": False},
                )
                if attempt >= self.max_retries or not retryable:
                    break
                self.last_retry_count += 1
                self.sleep(random.uniform(0.5, 1.0) * min(2**attempt, 5))
        detail = f"{type(last_error).__name__}: {last_error}" if last_error else "unknown error"
        raise LLMRequestError(f"LLM request failed after retries: {detail}") from last_error

    def _extract_content(self, completion: ChatCompletion) -> str:
        if not completion.choices:
            raise LLMGenerationError("LLM response did not include choices.")
        content = completion.choices[0].message.content
        if not isinstance(content, str):
            raise LLMGenerationError("LLM response did not include message content.")
        return content

    @staticmethod
    def _parse_content(content: str, schema: type[StructuredModel]) -> StructuredModel:
        cleaned = content.strip()
        if cleaned.startswith("```"):
            cleaned = cleaned.strip("`")
            if cleaned.startswith("json"):
                cleaned = cleaned[4:].strip()
        return schema.model_validate(json.loads(cleaned))


class BailianLLMService(OpenAICompatibleLLMService):
    def __init__(
        self,
        api_key: str,
        model: str,
        base_url: str = "https://dashscope.aliyuncs.com/compatible-mode/v1",
        timeout_seconds: float = 60.0,
        max_retries: int = 2,
        client: OpenAI | None = None,
    ) -> None:
        super().__init__(
            provider_name="Bailian",
            api_key=api_key,
            model=model,
            base_url=base_url,
            timeout_seconds=timeout_seconds,
            max_retries=max_retries,
            client=client,
            include_json_response_format=True,
            repair_prompt_language="zh",
        )


class DeepseekLLMService(OpenAICompatibleLLMService):
    def __init__(
        self,
        api_key: str,
        model: str,
        base_url: str = "https://api.deepseek.com",
        timeout_seconds: float = 60.0,
        max_retries: int = 2,
        client: OpenAI | None = None,
    ) -> None:
        super().__init__(
            provider_name="Deepseek",
            api_key=api_key,
            model=model,
            base_url=base_url,
            timeout_seconds=timeout_seconds,
            max_retries=max_retries,
            client=client,
            include_json_response_format=False,
            repair_prompt_language="en",
        )
