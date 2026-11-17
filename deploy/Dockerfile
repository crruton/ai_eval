# syntax=docker/dockerfile:1
FROM python:3.13-slim
WORKDIR /srv
COPY requirements.txt .
# За корпоративным прокси со своим сертификатом: docker build --secret id=pip_ca,src=ca.crt
RUN --mount=type=secret,id=pip_ca,required=false \
    if [ -s /run/secrets/pip_ca ]; then export PIP_CERT=/run/secrets/pip_ca; fi; \
    pip install --no-cache-dir -r requirements.txt
COPY app app
COPY packs packs
COPY web web
# Том с базой принадлежит непривилегированному пользователю, от которого работает сервис
RUN useradd --system --uid 10001 aieval && mkdir /data && chown aieval /data
ENV DATA_DIR=/data
VOLUME /data
EXPOSE 8080
# Меньше арен распределителя памяти glibc: без этого память процессов под нагрузкой с судьёй
# росла без плато (docs/05-production.md, «Длительный прогон»)
ENV MALLOC_ARENA_MAX=2
USER aieval
HEALTHCHECK --interval=30s --timeout=3s CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8080/healthz')"
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8080", "--no-access-log"]
