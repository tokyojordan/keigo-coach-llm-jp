FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    KEIGO_PUBLIC_DEMO=1 \
    PORT=8080

WORKDIR /app
COPY pyproject.toml README.md ./
COPY keigo_desk ./keigo_desk

RUN useradd --system --uid 10001 --no-create-home appuser
USER 10001

EXPOSE 8080
CMD ["python3", "-m", "keigo_desk", "--public-demo"]
