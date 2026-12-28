# Container for hosting the tutor (e.g. Google Cloud Run). Local use doesn't need this: see run.ps1.
FROM python:3.13-slim

# TZ: the study plan's "today" follows the learner's clock, not the server's UTC.
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    TZ=America/New_York \
    TUTOR_HOST=0.0.0.0 \
    TUTOR_DATA_DIR=/data

RUN apt-get update && apt-get install -y --no-install-recommends tzdata \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app
# This image comes without Python's own library compiled, and at run time nothing compiled is kept (see above), so every
# start would compile what it uses of it over again. (A file in it that can't be compiled is no reason not to build.)
RUN python -m compileall -q -x 'site-packages|/test/' "$(python -c 'import sysconfig; print(sysconfig.get_path("stdlib"))')" || true
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY tutor ./tutor
COPY web ./web
# Compiled once here: at run time nothing compiled is kept, so every start of the server, and every file that is read in,
# would do it over again.
RUN python -m compileall -q tutor

# Run as an ordinary user, not root: the code is read-only to it and it can write only to /data. The number
# is fixed because the data volume has to be mounted as belonging to it (deploy.ps1: uid=10001;gid=10001).
# If the volume isn't, the app says so and refuses to start, and the version already running carries on.
RUN groupadd --gid 10001 tutor \
    && useradd --uid 10001 --gid 10001 --create-home --shell /usr/sbin/nologin tutor \
    && mkdir -p /data && chown 10001:10001 /data
USER 10001:10001

CMD ["python", "-m", "tutor.server"]
