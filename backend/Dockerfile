FROM python:3.13.14-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PPR_DATA=/data
WORKDIR /app
COPY backend/requirements.txt /app/requirements.txt
COPY backend/constraints.txt /app/constraints.txt
RUN pip install --no-cache-dir -r requirements.txt && groupadd -g 10001 ppr && useradd -m -u 10001 -g 10001 ppr && mkdir /data && chown ppr:ppr /data
COPY alembic.ini /app/
COPY backend /app/backend
COPY ai_prompts /app/ai_prompts
COPY knowledge /app/knowledge
COPY templates /app/templates
USER ppr
CMD ["python", "-m", "uvicorn", "backend.main:app", "--host", "0.0.0.0", "--port", "8000", "--no-access-log"]
