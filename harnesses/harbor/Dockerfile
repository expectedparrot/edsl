ARG BASE=node:22-bookworm
FROM ${BASE} AS runtime
USER root
ENV PATH=/opt/venv/bin:$PATH
RUN if ! test -e /opt/venv/bin/python; then apt-get update && apt-get install -y python3-venv && python3 -m venv /opt/venv; fi
RUN npm install -g @openai/codex@0.175.0 --no-audit --no-fund && codex --version | grep 0.175.0 && npm cache clean --force
WORKDIR /study

FROM runtime AS common
RUN rm -rf /opt/edsl /opt/venv/bin/ep /opt/venv/bin/edsl /opt/venv/lib/python*/site-packages/edsl* && chown node:node /study && chmod 700 /root
# Codex uses /bin/bash -lc. Debian resets PATH in /etc/profile.
RUN echo 'export PATH="/opt/venv/bin:$PATH"' > /etc/profile.d/pilot.sh && pip install --no-cache-dir 'openai[aiohttp]==2.44.0'
COPY panel.py /root/panel.py
ENTRYPOINT ["python", "/root/panel.py"]

FROM common AS bare
RUN python -c "import importlib.util; assert not importlib.util.find_spec('edsl')" && ! command -v ep

FROM common AS skills
COPY edsl/ /opt/edsl/edsl/
COPY pyproject.toml README.md /opt/edsl/
ARG PIP_ARGS=""
RUN pip install --no-cache-dir ${PIP_ARGS} -e /opt/edsl && ep --help >/dev/null

FROM skills AS cli
RUN rm -rf /opt/edsl/edsl/skills/edsl-* && ep --help >/dev/null
