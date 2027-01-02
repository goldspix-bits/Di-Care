# The sign-in service without its consoles. It has no administrator.
FROM quay.io/keycloak/keycloak:26.4.7@sha256:9409c59bdfb65dbffa20b11e6f18b8abb9281d480c7ca402f51ed3d5977e6007
ENV KC_DB=dev-file \
    KC_CACHE=local \
    KC_FEATURES_DISABLED=admin,admin-api,account,account-api,impersonation,device-flow,ciba,par
RUN /opt/keycloak/bin/kc.sh build
COPY tools/demo/public/realm.json /opt/keycloak/data/import/di-care-demo-realm.json
# The web service is the only way in. It sends the public name along.
ENV KC_HTTP_ENABLED=true \
    KC_PROXY_HEADERS=xforwarded \
    JAVA_OPTS_KC_HEAP="-Xms64m -Xmx224m" \
    JAVA_OPTS_APPEND="-XX:-UseG1GC -XX:+UseSerialGC"
CMD ["start", "--optimized", "--import-realm"]
