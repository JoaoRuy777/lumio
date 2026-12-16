# Build a partir da raiz do repositório: a API usa os drivers do coletor
# (mesmo código para "Testar conexão" e para a coleta).
FROM python:3.12-slim
WORKDIR /app
COPY collector/requirements.txt collector-requirements.txt
COPY api/requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt -r collector-requirements.txt
COPY collector/lumio_collector ./lumio_collector
COPY worker/lumio_worker/__init__.py worker/lumio_worker/messages.py ./lumio_worker/
COPY api/lumio_api ./lumio_api
EXPOSE 8000
# Vários processos: uma montagem pesada (mapa, relatório) num deles não segura as outras telas.
# LUMIO_API_WORKERS no .env muda o número (padrão 4).
CMD ["sh", "-c", "exec uvicorn lumio_api.main:app --host 0.0.0.0 --port 8000 --proxy-headers --workers ${LUMIO_API_WORKERS:-4}"]
