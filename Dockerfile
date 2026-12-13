FROM python:3.11-slim
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 PYTHONUTF8=1
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt && useradd -m -u 10001 reviewer
COPY ecoaudit/ ecoaudit/
COPY domains/ domains/
COPY examples/ examples/
COPY mcp_servers/ mcp_servers/
RUN mkdir -p reports out state && chown -R reviewer:reviewer reports out state
USER reviewer
EXPOSE 8900
CMD ["python", "mcp_servers/ecoaudit_mcp.py", "--host", "0.0.0.0", "--port", "8900"]
