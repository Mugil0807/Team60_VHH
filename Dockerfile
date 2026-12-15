# Dev/runtime image for all Python commands (migrate, seed, tests, API).
# Python 3.11 matches the team contract; the host's Python is not used.
FROM python:3.11-slim

ENV PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /app

# Install dependencies first so this layer is cached until requirements.txt changes.
COPY requirements.txt .
# PIP_INSTALL_ARGS is empty in CI. Local SSL-intercept networks can pass
# --build-arg PIP_INSTALL_ARGS="--trusted-host pypi.org --trusted-host files.pythonhosted.org"
ARG PIP_INSTALL_ARGS=
RUN pip install ${PIP_INSTALL_ARGS} -r requirements.txt

# The repo is bind-mounted over /app by docker-compose (live code edits, no rebuild).
# This COPY is only so the image also works standalone (e.g. a deploy build).
COPY . .

CMD ["python", "-m", "app.db", "ping"]
