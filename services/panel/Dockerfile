FROM python:3.13-slim
RUN pip install --no-cache-dir "pywebpush>=2,<3"
WORKDIR /app
COPY app.py commands.json ./
COPY static ./static
ENV PYTHONUNBUFFERED=1
CMD ["python3", "app.py"]
