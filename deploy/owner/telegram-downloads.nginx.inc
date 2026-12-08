# Include only in the HTTPS server block. The bot listener is loopback-only.
location ^~ /owner-download/ {
    access_log off;
    error_log /dev/null crit;
    client_max_body_size 1k;
    proxy_request_buffering on;
    proxy_buffering off;
    proxy_read_timeout 900s;
    proxy_set_header Host $host;
    proxy_pass http://127.0.0.1:18002;
}
