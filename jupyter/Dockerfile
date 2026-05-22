# jupyter/Dockerfile
FROM jupyter/scipy-notebook:latest

USER root
RUN apt-get update && apt-get install -y --no-install-recommends postgresql-client && \
    rm -rf /var/lib/apt/lists/*
USER ${NB_UID}

RUN pip install --no-cache-dir \
    boto3 \
    s3fs \
    psycopg2-binary \
    python-dotenv \
    "great_expectations<1.0"
