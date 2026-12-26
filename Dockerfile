FROM python:3.11-slim
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 PORT=7860 MODEL_DIR=/home/app/.models DB_PATH=/home/app/voice.db
RUN useradd -m -u 1000 app
WORKDIR /home/app
COPY requirements*.txt ./
RUN pip install --no-cache-dir -r requirements.txt
USER app
COPY --chown=app:app scripts/fetch_model.py scripts/
RUN python scripts/fetch_model.py
COPY --chown=app:app voice/ voice/
COPY --chown=app:app public/ public/
CMD ["sh","-c","exec uvicorn voice.server:app --host 0.0.0.0 --workers 1 --port $PORT --no-access-log"]
