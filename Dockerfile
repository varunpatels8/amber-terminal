FROM python:3.12-slim-bookworm

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PORT=8000 \
    HOST=0.0.0.0

WORKDIR /app

COPY requirements.txt pyproject.toml README.md ./
COPY terminal ./terminal

RUN pip install --no-cache-dir -r requirements.txt \
    && useradd --create-home --uid 1000 amber \
    && chown -R amber:amber /usr/local/lib/python3.12/site-packages /app \
    && su amber -s /bin/sh -c 'python -c "from openbb import obb"'

USER amber

EXPOSE 8000

# AMBER_PASSWORD is required. The process exits if it is missing.
CMD ["python", "-m", "terminal.serve"]
