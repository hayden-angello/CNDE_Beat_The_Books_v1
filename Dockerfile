# One image for every job: the pipeline, the Streamlit app, the MCP server and the live capture.
# What a container does is decided by its command (see docker-compose.yml and cloud/deploy.sh).
FROM python:3.12-slim

WORKDIR /app
COPY requirements.txt requirements-cloud.txt ./
RUN pip install --no-cache-dir -r requirements.txt -r requirements-cloud.txt

COPY . .
ENV PYTHONUNBUFFERED=1 PORT=8080
EXPOSE 8080

# Default: serve the dashboard on $PORT, which is what Cloud Run expects. The service only accepts
# requests signed by Google IAM, and people reach it through `gcloud run services proxy`, whose page
# address differs from the service's own; Streamlit's same-origin check would refuse that connection.
CMD ["sh", "-c", "streamlit run app/streamlit_app.py --server.port=${PORT} --server.address=0.0.0.0 --server.headless=true --server.enableCORS=false --server.enableXsrfProtection=false"]
