FROM postgres:17.11
RUN apt-get update \
    && apt-get install -y --no-install-recommends python3-venv \
    && rm -rf /var/lib/apt/lists/* \
    && python3 -m venv /opt/patroni \
    && /opt/patroni/bin/pip install --no-cache-dir 'patroni[etcd3,psycopg3]==4.1.5'
ENV PATH=/opt/patroni/bin:/usr/lib/postgresql/17/bin:$PATH
USER postgres
ENTRYPOINT ["/opt/patroni/bin/patroni"]
