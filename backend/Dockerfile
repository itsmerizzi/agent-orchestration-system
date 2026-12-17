FROM python:3.12-slim

WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
# download Chroma's default embedding model at build time, not on every run
RUN python -c "from chromadb.utils.embedding_functions import DefaultEmbeddingFunction as E; E()(['warm up'])"
COPY app app
COPY tests tests

ENTRYPOINT ["python", "-m", "app.main"]
