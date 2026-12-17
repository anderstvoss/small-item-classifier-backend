#!/bin/sh
# LightDM supplies DISPLAY and XAUTHORITY. Never fail greeter startup because
# no screen is present or a USB adapter is still initializing.
timeout 8s /usr/local/sbin/sic-display-layout --force || :
exit 0
