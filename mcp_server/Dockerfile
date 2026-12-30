FROM python:3.12-slim

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt \
    && pip check \
    && python -c "from mcp.server.fastmcp import FastMCP; print('FastMCP import OK')"

COPY server.py .

EXPOSE 8090

ENV MCP_SSE_HOST=0.0.0.0
ENV MCP_SSE_PORT=8090

# Port 8090 nimmt Verbindungen an
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
  CMD python -c "import socket,os; socket.create_connection(('127.0.0.1', int(os.environ.get('MCP_SSE_PORT', '8090'))), 4).close()"

CMD ["python", "server.py"]

