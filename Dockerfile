# The free demo: recorded runs only, no credentials and no cloud calls.
FROM python:3.12-slim
WORKDIR /app
COPY pyproject.toml README.md ./
COPY requirements requirements
COPY riskguard riskguard
COPY data data
COPY docs/reports docs/reports
COPY .streamlit .streamlit
RUN pip install --no-cache-dir -c requirements/constraints.txt -e ".[ml,mcp,agents,app]" \
    && useradd --create-home app && mkdir -p data/private && chown app data/private
USER app
EXPOSE 8601
HEALTHCHECK --interval=15s --timeout=4s --start-period=40s CMD \
    ["python", "-c", "import urllib.request as u; u.urlopen('http://127.0.0.1:8600/health'); u.urlopen('http://127.0.0.1:8601/_stcore/health')"]
CMD ["python", "-m", "riskguard.app", "--ui-address", "0.0.0.0"]
