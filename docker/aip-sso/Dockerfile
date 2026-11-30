ARG API_BASE_IMAGE=langgenius/dify-api:1.20.0
FROM ${API_BASE_IMAGE}
USER root
COPY api/services/aip_sso /app/api/services/aip_sso
COPY api/controllers/web/aip_sso.py /app/api/controllers/web/aip_sso.py
COPY api/controllers/web/wraps.py /app/api/controllers/web/wraps.py
COPY api/services/web_passport_service.py /app/api/services/web_passport_service.py
COPY api/services/web_passport_gateways.py /app/api/services/web_passport_gateways.py
COPY api/services/web_authentication_adapters.py /app/api/services/web_authentication_adapters.py
COPY docker/aip-sso/patch_runtime.py /tmp/patch_aip_sso_runtime.py
RUN python /tmp/patch_aip_sso_runtime.py /app/api
USER dify
