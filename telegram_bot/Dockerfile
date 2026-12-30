FROM python:3.12-slim
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY bot.py .
RUN python -c "import bot; print('bot import OK')"
ENV PYTHONUNBUFFERED=1
# Der Bot erneuert /tmp/heartbeat in jeder Schleife (Long-Poll 25 s, Backoff max. 60 s)
HEALTHCHECK --interval=60s --timeout=5s --start-period=60s --retries=3 \
  CMD python -c "import os,sys,time; sys.exit(0 if time.time() - os.path.getmtime('/tmp/heartbeat') < 180 else 1)"
CMD ["python", "bot.py"]

