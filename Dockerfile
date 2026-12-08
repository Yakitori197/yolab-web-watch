# yolab-web-watch：離線可測的 CLI 映像。只用來執行，不含任何部署設定。
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONUTF8=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PYTHONPATH=/app/src

WORKDIR /app

# 依賴全部來自 PyPI 並以 hash 鎖定，不需要 git 等額外工具。
COPY requirements.lock .
RUN pip install --no-cache-dir --require-hashes -r requirements.lock

COPY src ./src

RUN useradd --create-home --uid 10001 app \
    && mkdir /work \
    && chown app:app /work
USER app
WORKDIR /work

ENTRYPOINT ["python", "-m", "yolab_web_watch"]
CMD ["--help"]
