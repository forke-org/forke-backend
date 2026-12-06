import json
import logging
import os
import re
import threading
import time

from dotenv import load_dotenv
from groq import (
    Groq,
    APIStatusError,
    APIConnectionError,
    APITimeoutError,
)
from pydantic import BaseModel


logger = logging.getLogger(__name__)

DEFAULT_RATE_LIMIT_COOLDOWN_SECONDS = 60.0
DEFAULT_AUTH_FAILURE_COOLDOWN_SECONDS = 3600.0


class GroqProvider:

    def __init__(
        self,
        rate_limit_cooldown_seconds=DEFAULT_RATE_LIMIT_COOLDOWN_SECONDS,
        auth_failure_cooldown_seconds=DEFAULT_AUTH_FAILURE_COOLDOWN_SECONDS,
    ):

        load_dotenv()

        self.model = os.getenv(
            "GROQ_MODEL",
            "openai/gpt-oss-120b"
        )
        self.rate_limit_cooldown_seconds = float(rate_limit_cooldown_seconds)
        self.auth_failure_cooldown_seconds = float(auth_failure_cooldown_seconds)
        self._lock = threading.Lock()
        self._cooldown_until: dict[int, float] = {}

        # Collect all configured Groq keys.
        key_entries = []

        for name, value in os.environ.items():

            if not value or not value.strip():
                continue

            if name == "GROQ_API_KEY":
                key_entries.append((1, value.strip()))

            elif re.fullmatch(r"GROQ_API_KEY_\d+", name):
                index = int(name.rsplit("_", 1)[1])
                key_entries.append((index, value.strip()))

        self.api_keys = [
            value
            for _, value in sorted(key_entries)
        ]

        if not self.api_keys:
            raise ValueError(
                "No Groq API keys configured."
            )

    def _ordered_key_indices(self, now: float) -> list[int]:
        """Return 0-based key indices with healthy keys first, then soonest-ready cooldown keys."""
        with self._lock:
            healthy = []
            cooling = []
            for idx in range(len(self.api_keys)):
                until = self._cooldown_until.get(idx, 0.0)
                if until <= now:
                    healthy.append(idx)
                else:
                    cooling.append((until, idx))
            cooling.sort()
            return healthy + [idx for _, idx in cooling]

    def _set_cooldown(self, key_index: int, seconds: float, reason: str):
        until = time.monotonic() + max(0.0, seconds)
        with self._lock:
            self._cooldown_until[key_index] = max(
                self._cooldown_until.get(key_index, 0.0),
                until,
            )
        logger.warning(
            "Groq key %d placed on %.0fs cooldown (%s).",
            key_index + 1,
            seconds,
            reason,
        )

    def _clear_cooldown(self, key_index: int):
        with self._lock:
            self._cooldown_until.pop(key_index, None)

    @staticmethod
    def _retry_after_seconds(exc: APIStatusError, default: float) -> float:
        response = getattr(exc, "response", None)
        headers = getattr(response, "headers", None)
        if headers:
            raw = headers.get("retry-after") or headers.get("Retry-After")
            if raw:
                try:
                    return max(1.0, float(raw))
                except (TypeError, ValueError):
                    pass
        return default

    def _create_client(self, api_key: str) -> Groq:
        return Groq(
            api_key=api_key,
            max_retries=0,
            timeout=30.0,
        )

    def generate_structured(
        self,
        prompt: str,
        response_schema: type[BaseModel]
    ) -> BaseModel:

        schema = response_schema.model_json_schema()

        system_prompt = f"""
Return a valid JSON object matching this schema:

{json.dumps(schema)}

Do not include markdown or additional text.
"""

        errors = []
        now = time.monotonic()
        ordered_indices = self._ordered_key_indices(now)

        for idx in ordered_indices:
            api_key = self.api_keys[idx]
            key_num = idx + 1

            try:
                client = self._create_client(api_key)

                response = client.chat.completions.create(
                    model=self.model,
                    messages=[
                        {
                            "role": "system",
                            "content": system_prompt
                        },
                        {
                            "role": "user",
                            "content": prompt
                        }
                    ],
                    response_format={
                        "type": "json_object"
                    },
                    temperature=0.2
                )

                content = response.choices[0].message.content

                if not content:
                    raise RuntimeError(
                        "Groq returned an empty response."
                    )

                data = json.loads(content)
                validated = response_schema.model_validate(data)
                self._clear_cooldown(idx)
                return validated

            except APIStatusError as exc:

                status = exc.status_code

                if status in {401, 403}:
                    self._set_cooldown(
                        idx,
                        self.auth_failure_cooldown_seconds,
                        f"HTTP {status}",
                    )
                    errors.append(f"Key {key_num}: HTTP {status}")
                    continue

                if status == 429:
                    cooldown = self._retry_after_seconds(
                        exc,
                        self.rate_limit_cooldown_seconds,
                    )
                    self._set_cooldown(idx, cooldown, "HTTP 429")
                    errors.append(f"Key {key_num}: HTTP 429")
                    continue

                retryable = status in {408, 409} or status >= 500
                if not retryable:
                    raise

                errors.append(
                    f"Key {key_num}: HTTP {status}"
                )

            except (APIConnectionError, APITimeoutError) as exc:

                errors.append(
                    f"Key {key_num}: {type(exc).__name__}"
                )

        raise RuntimeError(
            "All configured Groq API keys failed. "
            + "; ".join(errors)
        )
