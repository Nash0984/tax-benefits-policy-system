FROM amazon/aws-cli:2 AS aws-cli

FROM postgres:18-bookworm

RUN apt-get update \
    && apt-get install -y --no-install-recommends age python3 ca-certificates \
    && rm -rf /var/lib/apt/lists/*

COPY --from=aws-cli /usr/local/aws-cli /usr/local/aws-cli
COPY --from=aws-cli /usr/local/bin/aws /usr/local/bin/aws
COPY backup/job.py /opt/policy-system-backup/job.py

USER postgres

ENTRYPOINT ["python3", "/opt/policy-system-backup/job.py"]
