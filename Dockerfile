FROM ghcr.io/astral-sh/uv:python3.14-bookworm-slim
WORKDIR /app
RUN apt-get update && apt-get install -y --no-install-recommends libsndfile1 && rm -rf /var/lib/apt/lists/*
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy HF_HOME=/tmp/hf
COPY pyproject.toml uv.lock .python-version ./
RUN uv sync --frozen --no-dev
COPY wordtrue ./wordtrue
RUN useradd --uid 10001 wordtrue && mkdir -p data models && chown wordtrue data models
USER wordtrue
ENV WORDTRUE_HOST=0.0.0.0
VOLUME ["/app/data", "/app/models"]
EXPOSE 8420
HEALTHCHECK --interval=30s --timeout=5s --start-period=30s CMD [".venv/bin/python", "-c", "import urllib.request as u; u.urlopen('http://127.0.0.1:8420/healthz', timeout=4)"]
CMD [".venv/bin/python", "-m", "wordtrue.server"]
