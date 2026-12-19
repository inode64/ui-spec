#!/bin/sh
set -eu

dest=${1:?Pass the output directory}
mkdir -p "$dest/demo"
cp pages/index.html pages/privacy.html pages/site.css skills/assets/icon.png docs/images/checkout.png "$dest/"
cp demo/checkout.html "$dest/demo/index.html"
cp demo/demo.js "$dest/demo/"
cp skills/ui-spec/scripts/ui-spec-overlay.js "$dest/demo/overlay.js"
