import json
import os
import re

from dotenv import load_dotenv
from groq import (
    Groq,
    APIStatusError,
    APIConnectionError,
    APITimeoutError,
)
from pydantic import BaseModel


class GroqProvider:

    def __init__(self):

        load_dotenv()

        self.model = os.getenv(
            "GROQ_MODEL",
            "llama-3.3-70b-versatile"
        )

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

        for index, api_key in enumerate(self.api_keys, start=1):

            try:

                client = Groq(
                    api_key=api_key,
                    max_retries=0,
                    timeout=30.0
                )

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

                return response_schema.model_validate(data)

            except APIStatusError as exc:

                status = exc.status_code

                retryable = (
                    status in {401, 403, 408, 409, 429}
                    or status >= 500
                )

                if not retryable:
                    raise

                errors.append(
                    f"Key {index}: HTTP {status}"
                )

            except (APIConnectionError, APITimeoutError) as exc:

                errors.append(
                    f"Key {index}: {type(exc).__name__}"
                )

        raise RuntimeError(
            "All configured Groq API keys failed. "
            + "; ".join(errors)
        )
