# Both inputs are multi-platform OCI indexes verified by scripts/verify_coding_image_inputs.py.
FROM --platform=$TARGETPLATFORM node:22-bookworm@sha256:9e8b1147e80ab337b0f2f41bfac690fea276ca07260da6131096cee403152d63 AS node
FROM --platform=$TARGETPLATFORM python:3.12-bookworm@sha256:bbd44eaa651f18cc0807e7bc5f758bbfc87470bf3e27dd6e471022a9b325dd9d
COPY --from=node /usr/local/bin/node /usr/local/bin/node
COPY requirements.txt /opt/coding/requirements.txt
COPY requirements-test.txt /opt/coding/requirements-test.txt
COPY requirements-coding-worker.lock /opt/coding/requirements-coding-worker.lock
COPY scripts/verify_coding_worker_lock.py /opt/coding/verify_coding_worker_lock.py
RUN python -m pip install --no-cache-dir --require-hashes -r /opt/coding/requirements-coding-worker.lock \
    && python -m pip check \
    && python /opt/coding/verify_coding_worker_lock.py \
        --manifest /opt/coding/requirements-test.txt \
        --lock /opt/coding/requirements-coding-worker.lock \
        --check-installed
COPY policy.py worker.py /opt/coding/
RUN chmod -R a-w /opt/coding && mkdir -p /workspace && chown 10001:10001 /workspace
USER 10001:10001
WORKDIR /workspace
ENV HOME=/tmp PYTHONDONTWRITEBYTECODE=1 MY_AI_AGENT_DATA_DIR=/tmp/agent-data
ENTRYPOINT ["/bin/sleep", "infinity"]
