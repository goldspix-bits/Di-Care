# Keeps nothing: the data is made up, and made again each day.
FROM postgres:18.6@sha256:e3d24f6906d0760bf4da0dae872415391ededefad23fd471c47dc53b0ddf3c42
CMD ["postgres", "-c", "shared_buffers=64MB", "-c", "max_wal_size=128MB", \
     "-c", "min_wal_size=32MB", "-c", "fsync=off", "-c", "max_connections=40"]
