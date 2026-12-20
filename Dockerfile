# Container for hosting the tutor (e.g. Google Cloud Run). Local use doesn't need this: see run.ps1.
FROM python:3.13-slim

# TZ: the study plan's "today" follows the learner's clock, not the server's. The deploy says which
# (deploy.ps1: TUTOR_DEPLOY_TZ, or this computer's time zone); UTC is only what is used if nothing does.
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    TZ=UTC \
    TUTOR_HOST=0.0.0.0 \
    TUTOR_DATA_DIR=/data

RUN apt-get update && apt-get install -y --no-install-recommends tzdata \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY tutor ./tutor
COPY web ./web

# Run as an ordinary user, not root: the code is read-only to it and it can write only to /data. The number
# is fixed because the data volume has to be mounted as belonging to it (deploy.ps1: uid=10001;gid=10001).
# If the volume isn't, the app says so and refuses to start, and the version already running carries on.
RUN groupadd --gid 10001 tutor \
    && useradd --uid 10001 --gid 10001 --create-home --shell /usr/sbin/nologin tutor \
    && mkdir -p /data && chown 10001:10001 /data
USER 10001:10001

CMD ["python", "-m", "tutor.server"]
