# Guardian web app. Build from the repository root:  docker build -t guardian .
FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PORT=7860
WORKDIR /app
# LightGBM needs the OpenMP runtime
RUN apt-get update && apt-get install -y --no-install-recommends libgomp1 && rm -rf /var/lib/apt/lists/*
COPY guardian/requirements.txt guardian/requirements.txt
RUN pip install --no-cache-dir -r guardian/requirements.txt
COPY guardian guardian
# the trained impact model and the recorded evidence it shows (built by proto/impact.py and proto/real_herds.py)
COPY proto/out/impact_p10.txt proto/out/impact_p50.txt proto/out/impact_p90.txt proto/out/impact_metrics.json \
     proto/out/real_herds.json proto/out/router.json proto/out/
RUN useradd -m app && chown -R app /app
USER app
EXPOSE 7860
# Set DELTA_TESTNET_KEY and DELTA_TESTNET_SECRET as secrets on the host to send real testnet orders.
CMD ["sh", "-c", "uvicorn guardian.app:app --host 0.0.0.0 --port ${PORT}"]
