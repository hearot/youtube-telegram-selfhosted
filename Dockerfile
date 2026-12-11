FROM python:3.14-slim-trixie AS build

RUN python -m venv /venv
COPY requirements.txt .
RUN /venv/bin/pip install --no-cache-dir --require-hashes -r requirements.txt

FROM python:3.14-slim-trixie

RUN apt-get update \
    && apt-get install --yes --no-install-recommends ffmpeg \
    && rm -rf /var/lib/apt/lists/*

ENV PATH="/venv/bin:$PATH" \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

COPY --from=build /venv /venv
COPY youtube_telegram_selfhosted /app/youtube_telegram_selfhosted

# The volume mounted here is going to have the same owner.
RUN install -d -o nobody -g nogroup -m 700 /run/downloader

WORKDIR /app
USER nobody
ENTRYPOINT ["python", "-m", "youtube_telegram_selfhosted"]
