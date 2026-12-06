FROM apache/airflow:3.4.0-python3.13

# The project's dependencies (pandas 3, dbt, scikit-learn, soccerdata...) live
# in their own venv, separate from Airflow's, so the two never conflict.
# Tasks call /opt/project-venv/bin/python and /opt/project-venv/bin/dbt.
USER root
COPY --from=ghcr.io/astral-sh/uv:latest /uv /usr/local/bin/uv
RUN mkdir -p /opt/project-venv && chown airflow:0 /opt/project-venv

USER airflow
ENV UV_PROJECT_ENVIRONMENT=/opt/project-venv \
    UV_PYTHON_DOWNLOADS=never \
    UV_LINK_MODE=copy
WORKDIR /tmp/project
COPY --chown=airflow:0 pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project --python /usr/local/bin/python

WORKDIR /opt/airflow
