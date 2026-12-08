#!/bin/bash
set -eu
export LC_ALL=C

if (( $# )); then
    [[ ${#1} -le 5400 && "$1" =~ ^[A-Za-z0-9+/]+={0,2}$ ]] || exit 2
    [[ $# -eq 1 || ( $# -eq 2 && "$2" == "--checksum" ) ]] || exit 2
    cd -- "${OMK_OWNER_SOURCE:?}"
    exec "${OMK_OWNER_PYTHON:?}" -m omk.owner.telegram --socket \
        "${OMK_OWNER_SOCKET:-/run/omk-telegram-owner.sock}" download "$@"
fi

owner_tmux() {
    tmux -L "${OMK_OWNER_TMUX_SERVER:-omkalitycraft-owner-tui-hourly}" "$@"
}

# Read feedback independently of outgoing clipboard and download requests.
receive_download_status() {
    local status
    while IFS= read -r status; do
        if [[ "$status" =~ ^[0-9a-f]{32}\ [0-9]{1,19}\ (choosing|opening|done|cancelled|error|corrupt|timeout|busy|copying\ [0-9]{1,19}\ [0-9]{1,19})$ ]]; then
            printf '%s' "$status" | owner_tmux load-buffer -b omk-file-download-status - 2>/dev/null || :
        fi
    done
}

receive_download_status <&0 &
feedback_pid=$!
trap 'kill "$feedback_pid" 2>/dev/null || :' EXIT

directory=/var/lib/omkalitycraft-owner-reports
file="$directory/OmkalityCraft-Wipe.log"

report_version() {
    stat -c '%d:%i:%y' -- "$1" 2>/dev/null || :
}

shopt -s nullglob
declare -A sent_crashes=()
for crash in "$directory"/client-crash-*.json; do
    sent_crashes["$crash"]=$(report_version "$crash")
done

# A report already present at connection time is history.
sent=$(report_version "$file")
while :; do
    if code=$(owner_tmux show-buffer -b omk-invite-clipboard \; delete-buffer -b omk-invite-clipboard 2>/dev/null); then
        case "$code" in
            ''|*[!A-Za-z0-9_-]*) ;;
            *) if [[ ${#code} -le 128 ]]; then
                   printf 'CLIP '
                   printf '%s' "$code" | base64 -w0
                   printf '\n'
               fi ;;
        esac
    fi
    if path=$(owner_tmux show-buffer -b omk-backup-clipboard \; delete-buffer -b omk-backup-clipboard 2>/dev/null); then
        if [[ ${#path} -le 512 && "$path" =~ ^/[A-Za-z0-9._/-]+\.zip$ && "$path" != */../* && "$path" != */./* ]]; then
            printf 'CLIP_PATH '
            printf '%s' "$path" | base64 -w0
            printf '\n'
        fi
    fi
    if selection=$(owner_tmux show-buffer -b omk-file-download \; delete-buffer -b omk-file-download 2>/dev/null); then
        prefix='DOWNLOAD '
        if [[ "$selection" =~ ^([0-9a-f]{32})\ (.*)$ ]]; then
            prefix+="${BASH_REMATCH[1]} "
            selection=${BASH_REMATCH[2]}
        fi
        if [[ -n "$selection" && ${#selection} -le 3900 ]]; then
            printf '%s' "$prefix"
            printf '%s' "$selection" | base64 -w0
            printf '\n'
        fi
    fi
    current=$(report_version "$file")
    if [ -n "$current" ] && [ "$current" != "$sent" ]; then
        head -c 8193 -- "$file" | base64 -w0
        sent=$current
    fi
    printf '\n'
    for crash in "$directory"/client-crash-*.json; do
        [[ -f "$crash" && ! -L "$crash" ]] || continue
        name=${crash##*/}
        [[ "$name" =~ ^client-crash-([0-9a-f]{32})\.json$ ]] || continue
        id=${BASH_REMATCH[1]}
        current=$(report_version "$crash")
        if [[ -n "$current" && "$current" != "${sent_crashes[$crash]-}" ]]; then
            if data=$(head -c 98305 -- "$crash" | base64 -w0) && [[ -n "$data" ]]; then
                printf 'CRASH %s %s\n' "$id" "$data"
                sent_crashes["$crash"]=$current
            fi
        fi
    done
    for crash in "${!sent_crashes[@]}"; do
        [[ -e "$crash" ]] || unset 'sent_crashes[$crash]'
    done
    sleep 1
done
