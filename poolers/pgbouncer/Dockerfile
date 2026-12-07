FROM postgres:16-alpine
RUN apk add --no-cache pgbouncer
USER postgres
ENTRYPOINT []
CMD ["pgbouncer", "/etc/pgbouncer/pgbouncer.ini"]
