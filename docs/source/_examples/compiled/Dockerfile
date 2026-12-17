FROM python:3.11-slim AS install
COPY wheels/ /wheels/
RUN python -m venv /opt/sim && \
    /opt/sim/bin/pip install --no-index --find-links=/wheels \
        --only-binary=:all: 'pyfcstm[compiled]' && \
    /opt/sim/bin/pip check

FROM python:3.11-slim
COPY --from=install /opt/sim /opt/sim
RUN useradd --create-home --uid 10001 sim
ENV HOME=/home/sim
WORKDIR /home/sim
COPY --chown=sim:sim check_tank.py ./
USER sim
ENTRYPOINT ["/opt/sim/bin/python", "-I", "check_tank.py"]
