FROM ubuntu:22.04 AS compiler
RUN apt-get update && apt-get install -y --no-install-recommends \
    ca-certificates curl python3 gcc g++ binutils libtinfo5 libtinfo6 libncurses5 libxml2 libssl3 \
    && rm -rf /var/lib/apt/lists/*
ARG CANGJIE_URL="https://cangjie-lang.cn/v1/files/auth/downLoad?nsId=142267&fileName=cangjie-sdk-linux-x64-1.0.5.tar.gz&objectKey=698acf46bd66ae22b62330b0"
RUN curl --fail --location --retry 3 "$CANGJIE_URL" -o /tmp/cangjie.tar.gz \
    && echo 'bacad84df8e0281c5395bab4c40e481e3ea6cc712eed5c953903b0d561a14562  /tmp/cangjie.tar.gz' | sha256sum -c - \
    && tar -xzf /tmp/cangjie.tar.gz -C /opt && rm /tmp/cangjie.tar.gz
ENV CANGJIE_HOME=/opt/cangjie
ENV PATH="/opt/cangjie/bin:${PATH}"
ENV LD_LIBRARY_PATH=/opt/cangjie/runtime/lib/linux_x86_64_cjnative
WORKDIR /app
COPY ranked_choice.cj ./
COPY scripts/build_runner.py scripts/build_runner.py
RUN python3 scripts/build_runner.py

FROM python:3.12-slim-bookworm
RUN apt-get update && apt-get install -y --no-install-recommends libatomic1 libstdc++6 libgcc-s1 util-linux \
    && rm -rf /var/lib/apt/lists/* \
    && useradd --system --uid 10001 --create-home voting
WORKDIR /app
COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt
COPY --from=compiler /app/build/ranked-choice /app/build/ranked-choice
COPY --from=compiler /opt/cangjie/runtime/lib/linux_x86_64_cjnative /opt/cangjie/runtime/lib/linux_x86_64_cjnative
COPY --from=compiler /opt/cangjie/LICENSE /opt/cangjie/LICENSE
COPY --from=compiler /opt/cangjie/Open_Source_Software_Notice.docx /opt/cangjie/Open_Source_Software_Notice.docx
COPY ranked_choice.cj /app/ranked_choice.cj
COPY web web
COPY scripts/start.sh scripts/start.sh
ENV LD_LIBRARY_PATH=/opt/cangjie/runtime/lib/linux_x86_64_cjnative \
    DATABASE_PATH=/data/voting.sqlite \
    COOKIE_SECURE=1 \
    PYTHONUNBUFFERED=1
RUN chmod -R a+rX /opt/cangjie /app/web && echo '/opt/cangjie/runtime/lib/linux_x86_64_cjnative' > /etc/ld.so.conf.d/cangjie.conf && ldconfig
RUN echo '1 1 1 1 0' | runuser -u voting -- /app/build/ranked-choice
RUN runuser -u voting -- python -c "from pathlib import Path; assert Path('/app/web/static/cjr-minus-logo.jpg').read_bytes()"
EXPOSE 8000
CMD ["sh", "scripts/start.sh"]
