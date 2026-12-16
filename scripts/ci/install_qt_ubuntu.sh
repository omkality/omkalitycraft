#!/usr/bin/env bash
# The Ubuntu 24.04 runner also configures third-party feeds unrelated to Qt.
set -euo pipefail

sources=/etc/apt/sources.list.d/ubuntu.sources
if [[ ! -s "$sources" ]]; then
    echo "Missing Ubuntu archive sources: $sources" >&2
    exit 1
fi

apt=(apt-get
    -o "Dir::Etc::sourcelist=$sources"
    -o Dir::Etc::sourceparts=-
    -o APT::Get::List-Cleanup=false
)
if (( EUID != 0 )); then
    apt=(sudo "${apt[@]}")
fi
"${apt[@]}" update --error-on=any
"${apt[@]}" install -y --no-install-recommends libegl1 libopengl0
