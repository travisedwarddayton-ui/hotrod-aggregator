# FastAPI read-model seam. Runs in a container so dockerd binds the port (the spine/agents stay
# Python; this is just the read API the Flutter client consumes). Build context = repo root.
FROM python:3.12-slim
WORKDIR /app
COPY api/requirements-api.txt .
RUN pip install --no-cache-dir -r requirements-api.txt
COPY knowledge ./knowledge
COPY api ./api
ENV MONGO_URI=mongodb://localhost:27017
EXPOSE 8077
CMD ["uvicorn", "api.main:app", "--host", "0.0.0.0", "--port", "8077"]
