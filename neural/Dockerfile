FROM python:3.11-slim
WORKDIR /app
COPY requirements.txt /tmp/requirements.txt
RUN python -m pip install --no-cache-dir --index-url https://download.pytorch.org/whl/cpu -r /tmp/requirements.txt
EXPOSE 8765
CMD ["python", "/app/sidecar.py", "--model", "/models/controller.pt"]
