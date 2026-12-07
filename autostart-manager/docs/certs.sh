#!/bin/bash
set -e
/usr/bin/rsync -av --delete /Users/zhangling/backup/certs/ /tmp/certs/
echo "[$(date '+%F %T')] certs 同步完成"