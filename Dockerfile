FROM python:3.11-slim
ENV PYTHONUNBUFFERED=1 DATA_DIR=/data
WORKDIR /app
COPY server.py .
RUN mkdir -p /data
VOLUME ["/data"]
EXPOSE 8080
CMD ["python3", "server.py"]
