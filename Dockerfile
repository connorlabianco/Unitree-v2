FROM python:3.12-slim
ENV PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1
WORKDIR /app
COPY requirements.txt .
RUN pip install -r requirements.txt
COPY pyproject.toml ./
COPY unitree ./unitree
COPY sql ./sql
COPY scripts ./scripts
COPY frontend ./frontend
COPY docs ./docs
COPY reports ./reports
RUN mkdir -p data reports
EXPOSE 8000
CMD ["sh", "-c", "uvicorn unitree.api.main:app --host 0.0.0.0 --port ${PORT:-8000}"]
