location = /reports/client {
    limit_except POST { deny all; }
    client_max_body_size 128k;
    proxy_set_header Host $host;
    proxy_set_header Authorization $http_authorization;
    proxy_pass http://127.0.0.1:18001;
}
