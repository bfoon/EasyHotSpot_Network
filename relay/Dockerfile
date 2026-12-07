FROM python:3.12-alpine
COPY ehs_relay.py /app/ehs_relay.py
VOLUME /data
EXPOSE 51831/tcp 40000-40999/udp
ENTRYPOINT ["python3", "/app/ehs_relay.py", "--state", "/data/pairs.json"]
