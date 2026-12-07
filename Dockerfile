# For Google Cloud Run (matches the existing Google/GCE stack). Cloud Run sets $PORT.
FROM python:3.12-slim
WORKDIR /app
COPY requirements-prod.txt .
RUN pip install --no-cache-dir -r requirements-prod.txt
COPY . .
ENV JOBCAST_SNAPSHOT=/app/data/demo/snapshot.json
# The made-up college at /college/sample. Real colleges go in JOBCAST_COLLEGES on the host, never here.
ENV JOBCAST_COLLEGE_SAMPLE=1
# The made-up high school at /school/sample. Real schools go in JOBCAST_SCHOOLS on the host, never here.
ENV JOBCAST_SCHOOL_SAMPLE=1
# Timeout is generous: the research tiers run Claude with web search, which can take minutes.
CMD exec gunicorn wsgi:app --bind 0.0.0.0:$PORT --workers 2 --threads 8 --worker-class gthread --timeout 240 --graceful-timeout 30 --keep-alive 5
