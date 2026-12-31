FROM mcr.microsoft.com/playwright/python:v1.66.1-noble@sha256:1d5f6a9023d01cfbde83df74ac04bd7993bdde2ca3533ae78d1d06db8a2bc9f2
# The image ships the browsers and a small ffmpeg, but not the Python packages.
RUN pip install --no-cache-dir --break-system-packages playwright==1.66.1 pillow==13.0.0
COPY --chmod=644 capture.py film.py /app/
CMD ["python", "-u", "/app/capture.py"]
