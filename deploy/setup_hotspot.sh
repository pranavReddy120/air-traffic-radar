#!/usr/bin/env bash
#
# setup_hotspot.sh -- let the window box make its own Wi-Fi when it is
# somewhere it does not know. Run once ON THE PI, as root:
#
#     sudo deploy/setup_hotspot.sh 'the-hotspot-password'
#
# deploy_pi.sh runs this for you (see the end of that script).
#
# HOW IT BEHAVES
#   A known network in range (home)   joins it, exactly as before
#   Nothing known in range            becomes Wi-Fi "skybox", Pi at 10.42.0.1
#
# The desk unit tries "skybox" first and home second, so it finds the Pi
# either way, and moving the pair to a new city needs no laptop at all.
#
# NetworkManager does the choosing: both profiles autoconnect, and the home
# one has the higher priority, so it wins whenever it is actually in range.
# One known gap: if the router is still booting when the Pi comes up (after
# a power cut), the Pi falls back to the hotspot and stays there until the
# next reboot. The desk unit does not care -- it tries "skybox" first.

set -euo pipefail

PSK="${1:?usage: setup_hotspot.sh PASSWORD (8+ characters)}"
NAME=skybox-hotspot

nmcli con delete "$NAME" >/dev/null 2>&1 || true
nmcli con add type wifi ifname wlan0 con-name "$NAME" ssid skybox \
    802-11-wireless.mode ap \
    802-11-wireless.band bg \
    802-11-wireless.channel 6 \
    ipv4.method shared ipv4.addresses 10.42.0.1/24 \
    ipv6.method disabled \
    wifi-sec.key-mgmt wpa-psk wifi-sec.psk "$PSK" \
    connection.autoconnect yes \
    connection.autoconnect-priority -10 >/dev/null

# 2.4 GHz only (band bg): the ESP32 has no 5 GHz radio.
echo "hotspot profile '$NAME' ready: SSID skybox, Pi at 10.42.0.1"
nmcli -t -f NAME,AUTOCONNECT-PRIORITY con show | grep -v '^lo:'
