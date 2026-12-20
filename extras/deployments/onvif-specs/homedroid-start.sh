#!/bin/sh
# Homedroid deployment entry for the ONVIF specs viewer (onvif/specs @ 6b4845a9, 2026-12-16).
# Stateless: serves ./site read-only; lxml (from ./wheels, installed offline by Homedroid's pip) renders the spec XML.
set -eu
cd "$(dirname "$0")"
# Loopback only: Tailscale (userspace) still reaches it, the Wi-Fi LAN does not.
exec .venv/bin/python -I serve.py
