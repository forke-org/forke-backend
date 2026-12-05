FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /app

COPY retrieval_pipeline/requirements.txt retrieval_pipeline/requirements.txt
RUN pip install --no-cache-dir -r retrieval_pipeline/requirements.txt

COPY . .

EXPOSE 8000

CMD ["uvicorn", "retrieval_pipeline.src.api:app", "--host", "0.0.0.0", "--port", "8000"]

