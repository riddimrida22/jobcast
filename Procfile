web: gunicorn wsgi:app --bind 0.0.0.0:$PORT --workers 1 --threads 12 --worker-class gthread --timeout 60 --graceful-timeout 30 --keep-alive 5
