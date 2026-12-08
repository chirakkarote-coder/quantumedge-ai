# QuantumEdge AI(TM) API (paper trading only). Build context: the app folder.
FROM python:3.12-slim
WORKDIR /app
COPY backend/requirements.txt backend/requirements-optional.txt backend/
RUN pip install --no-cache-dir -r backend/requirements.txt -r backend/requirements-optional.txt
COPY backend backend
COPY frontend/dist frontend/dist
ENV QE_OPERATING_MODE=PAPER
WORKDIR /app/backend
RUN python -m qe.cli lock
EXPOSE 8000
CMD ["uvicorn", "qe.api.main:app", "--host", "0.0.0.0", "--port", "8000"]
