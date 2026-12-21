FROM python:3.12-slim

# ffmpeg for rendering, DejaVu for Latin fallback, Noto Sans Myanmar for subtitles
RUN apt-get update \
 && apt-get install -y --no-install-recommends ffmpeg fontconfig fonts-dejavu-core curl ca-certificates \
 && mkdir -p /usr/share/fonts/truetype/noto \
 && curl -fsSL -o /usr/share/fonts/truetype/noto/NotoSansMyanmar.ttf \
      "https://github.com/google/fonts/raw/main/ofl/notosansmyanmar/NotoSansMyanmar%5Bwdth%2Cwght%5D.ttf" \
 && fc-cache -f \
 && apt-get purge -y curl && apt-get autoremove -y \
 && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY app.py pipeline.py ./
COPY templates ./templates
RUN mkdir -p jobs && useradd -m appuser && chown -R appuser /app
USER appuser

ENV PORT=5000 HOST=0.0.0.0 PYTHONUNBUFFERED=1
EXPOSE 5000

# One worker: jobs/queue state lives in this process. Threads serve requests
# while renders run in background threads (MAX_CONCURRENT_JOBS controls them).
CMD ["sh", "-c", "gunicorn -w 1 --threads 8 --timeout 120 -b 0.0.0.0:${PORT} app:app"]
