#!/usr/bin/env bash
# Quick health check: service state, last log lines, report.
cd /opt/bbbot
systemctl is-active bbbot && echo
journalctl -u bbbot -n 25 --no-pager
echo
sudo -u bbbot .venv/bin/python -m bbbot report
