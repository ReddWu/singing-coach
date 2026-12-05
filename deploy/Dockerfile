# Voiceline recognition server (PDF / photo / numbered notation -> MusicXML) for a free Hugging Face Docker Space.
# The Space needs only this one file: it pulls the code from the public repo at build time.
FROM python:3.12-slim-bookworm
COPY --from=ghcr.io/astral-sh/uv:latest /uv /uvx /usr/local/bin/
RUN apt-get update && apt-get install -y --no-install-recommends git libgl1 libglib2.0-0 libgomp1 && rm -rf /var/lib/apt/lists/*
RUN useradd -m -u 1000 user
USER user
ENV HOME=/home/user UV_LINK_MODE=copy PYTHONUNBUFFERED=1 VOICELINE_PUBLIC=1 PORT=7860
# change this number to rebuild with the newest code
ARG REV=1
RUN git clone --depth 1 https://github.com/ReddWu/singing-coach /home/user/app
WORKDIR /home/user/app
# Read one sample page at build time: downloads the homr and OCR models into the image and proves the pipeline runs.
RUN python deploy/warm.py
EXPOSE 7860
CMD ["python", "server.py"]
