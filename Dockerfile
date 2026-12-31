FROM python:3.11-slim-bookworm

# 1. Runtime, Memory & Timezone Environment
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    MALLOC_ARENA_MAX=2 \
    MALLOC_TRIM_THRESHOLD_=131072 \
    TZ="Asia/Kolkata"

WORKDIR /app

# media_probe.py needs ffprobe when native metadata parsing fails.
RUN apt-get update && apt-get install -y --no-install-recommends \
    ffmpeg \
    tzdata \
    && ln -fs /usr/share/zoneinfo/$TZ /etc/localtime && echo $TZ > /etc/timezone \
    && rm -rf /var/lib/apt/lists/* /var/cache/apt/archives/*

# Build only the optimized bytecode used by the main imports at startup.
COPY requirements.txt .
RUN python -m pip install --no-cache-dir --no-compile --prefer-binary -r requirements.txt \
    && python -m pip check \
    && PYTHONDONTWRITEBYTECODE= python -O -c "import aiohttp, dns, kuricrypt, lru, orjson, pymongo, pyrogram, uvloop" \
    && ffprobe -version > /dev/null

COPY . .
EXPOSE 8080
CMD ["python", "-O", "bot.py"]
