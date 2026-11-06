import json
import os

from dotenv import load_dotenv
from google import genai
from google.genai import types
from pydantic import BaseModel


class GeminiProvider:

    def __init__(self):

        load_dotenv()

        api_key = os.getenv("GEMINI_API_KEY")
        self.model = os.getenv("GEMINI_MODEL")

        if not api_key:
            raise ValueError(
                "GEMINI_API_KEY is missing from the .env file."
            )

        if not self.model:
            raise ValueError(
                "GEMINI_MODEL is missing from the .env file."
            )

        self.client = genai.Client(api_key=api_key)

    def generate_structured(
        self,
        prompt: str,
        response_schema: type[BaseModel]
    ) -> BaseModel:

        response = self.client.models.generate_content(
            model=self.model,
            contents=prompt,
            config=types.GenerateContentConfig(
                response_mime_type="application/json",
                response_schema=response_schema,
                temperature=0.2
            )
        )

        if response.parsed is not None:

            if isinstance(response.parsed, response_schema):
                return response.parsed

            return response_schema.model_validate(
                response.parsed
            )

        if not response.text:
            raise RuntimeError(
                "Gemini returned an empty response."
            )

        data = json.loads(response.text)

        return response_schema.model_validate(data)
