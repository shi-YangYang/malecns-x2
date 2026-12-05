FROM python:3.12-slim-bookworm
WORKDIR /opt/exhibit
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=/opt/exhibit/backend/src:/opt/exhibit/src
# The venue reads an already-built graph. No training stack, raw tables or ROS.
RUN python -m pip install --disable-pip-version-check --no-cache-dir --only-binary=:all: numpy==2.5.5 scipy==1.18.1 langgraph==1.2.24 tokenizers==0.23.3
COPY src/malecns_lab/ src/malecns_lab/
COPY backend/src/malecns_backend/ backend/src/malecns_backend/
COPY frontend/ frontend/
COPY scripts/start_exhibit.py scripts/pc2_client.py scripts/
COPY scripts/voice/exhibit_voice.py scripts/voice/asr.py scripts/voice/model.mjs scripts/voice/
COPY deploy/venue-entry.py deploy/
# Build contexts can contain owner-only source files; the runtime uses the host UID.
RUN chmod -R a+rX src backend frontend scripts deploy
USER 65532:65532
ENTRYPOINT ["python", "deploy/venue-entry.py"]
