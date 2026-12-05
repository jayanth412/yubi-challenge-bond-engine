# Standard library only: nothing is installed at build time.
FROM python:3.13.7-slim-bookworm

RUN useradd --create-home --uid 10001 engine
WORKDIR /app
COPY --chown=engine:engine . .
ENV PYTHONPATH=/app/src PYTHONDONTWRITEBYTECODE=1 PYTHONHASHSEED=0 PYTHONUNBUFFERED=1
USER engine
EXPOSE 8080

# Default: tests, sample pricing and benchmark. Service mode:
#   docker run -p 8080:8080 bond-engine python -m bondengine serve --host 0.0.0.0
CMD ["sh", "-c", "python -m unittest discover -s tests -t . && python -m bondengine demo && python bench/benchmark.py"]
