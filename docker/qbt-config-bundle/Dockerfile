FROM python:3.12-alpine

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    QBT_BUNDLE_DIR=/bundle \
    QBT_CONFIG_DIR=/config/qBittorrent

WORKDIR /bundle

COPY VERSION qbt_init.py common.json web_clientdata.json /bundle/
COPY profiles/ /bundle/profiles/
COPY engines/ /bundle/engines/

ENTRYPOINT ["python3", "/bundle/qbt_init.py"]
