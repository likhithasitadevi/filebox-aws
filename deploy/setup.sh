#!/usr/bin/env bash
# Run on the Ubuntu 24.04 master EC2 instance:  sudo bash deploy/setup.sh YOUR-BUCKET-NAME
set -euo pipefail
BUCKET="${1:?Give your user-files bucket name}"
cd "$(dirname "$0")/.."

apt-get update
apt-get install -y nginx python3-venv stress-ng
id filebox &>/dev/null || useradd --system --no-create-home filebox
install -d /opt/filebox
cp -r app.py storage.py requirements.txt templates static /opt/filebox/
python3 -m venv /opt/filebox/venv
/opt/filebox/venv/bin/pip install -r /opt/filebox/requirements.txt

cat > /etc/filebox.env <<ENV
FILEBOX_MODE=aws
AWS_REGION=ap-south-2
USER_FILES_BUCKET=$BUCKET
LOG_FILE=/var/log/filebox/app.log
COOKIE_SECURE=0
ENV

cp deploy/filebox.service /etc/systemd/system/
cp deploy/nginx.conf /etc/nginx/sites-available/filebox
ln -sf /etc/nginx/sites-available/filebox /etc/nginx/sites-enabled/filebox
rm -f /etc/nginx/sites-enabled/default
systemctl daemon-reload
systemctl enable filebox nginx
systemctl restart filebox
nginx -t
systemctl restart nginx
sleep 3
curl -fsS http://localhost/health && echo "  FileBox is running"
