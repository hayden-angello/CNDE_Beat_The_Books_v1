# The live capture service alone: three small libraries, no pandas, no model.
# Built from the repo root: docker build -f stream/Dockerfile .
FROM python:3.12-slim
WORKDIR /app
COPY stream/requirements.txt stream/requirements.txt
RUN pip install --no-cache-dir -r stream/requirements.txt
COPY stream stream
ENV PYTHONUNBUFFERED=1
CMD ["python", "-m", "stream.service"]
