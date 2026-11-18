FROM python:3.12-slim
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 SCOUT_DB=/data/jobs.sqlite
WORKDIR /app
COPY scout.py core.py matching.py sources.py web.py config.json ./
COPY static ./static
RUN useradd --uid 10001 --create-home scout && mkdir -p /data && chown -R scout:scout /app /data
USER scout
EXPOSE 8765
HEALTHCHECK --interval=30s --timeout=5s CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8765/healthz',timeout=3)"
CMD ["python","scout.py","run","--host","0.0.0.0"]
