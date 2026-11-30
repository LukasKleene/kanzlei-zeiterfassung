# Server-Abbild für Linux-Server oder Windows-Server mit Docker.
FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 KZ_DATEN=/daten KZ_PORT=8080 TZ=Europe/Berlin
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY zeiterfassung ./zeiterfassung
RUN useradd --system --uid 1000 kanzlei && mkdir /daten && chown kanzlei /daten
USER kanzlei
VOLUME ["/daten"]
EXPOSE 8080
HEALTHCHECK --interval=60s --timeout=5s CMD python -c "import urllib.request;urllib.request.urlopen('http://127.0.0.1:8080/api/health')" || exit 1
CMD ["python", "-m", "zeiterfassung"]
