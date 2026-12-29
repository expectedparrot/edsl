FROM ep-survey-evals:local
USER root
RUN rm -rf /opt/edsl && rmdir /study/submission && chmod 700 /root
COPY source/ /opt/edsl/
ARG REVISION
LABEL org.expectedparrot.edsl.revision="${REVISION}"
USER node
RUN ep skills show expectedparrot >/dev/null && python -c "from edsl import Survey"
USER root
