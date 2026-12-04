FROM python:3.11-slim
RUN apt-get update && apt-get install -y git curl nodejs npm rustc cargo && rm -rf /var/lib/apt/lists/*
# Install linters
RUN pip install --no-cache-dir ruff
RUN npm install -g eslint
RUN curl -sSfL https://raw.githubusercontent.com/golangci/golangci-lint/master/install.sh | sh -s -- -b /usr/local/bin v1.55.0
RUN rustup component add clippy 2>/dev/null || curl --proto '=https' --tlsv1.2 -sSf https://sh.rustup.rs | sh -s -- -y && . ~/.cargo/env && rustup component add clippy
ENV PATH="/root/.cargo/bin:${PATH}"
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
# Install opencode (the AI coding agent)
RUN curl -fsSL https://opencode.ai/v2/install | bash && /root/.opencode/bin/opencode --version
ENV PATH="/root/.opencode/bin:${PATH}"
# Copy bug_hunter package and config
COPY bug_hunter/ ./bug_hunter/
COPY bug_hunter_config.json .
COPY .bug_hunt_state.json .
COPY worker.py .
# Healthcheck
HEALTHCHECK --interval=30s --timeout=10s --start-period=10s --retries=3 \
  CMD python -c "import sys; sys.exit(0)"
CMD ["python", "/app/worker.py"]
