FROM python:3.10-slim

# Prevent Python from writing .pyc files and enable unbuffered logging for clean Docker logs
ENV PYTHONDONTWRITEBYTECODE=1
ENV PYTHONUNBUFFERED=1

WORKDIR /workspace

# Copy requirements list from the local context into the container partition
COPY ./app/requirements.txt /workspace/requirements.txt

# Update pip and install packages
RUN pip install --no-cache-dir --upgrade pip \
    && pip install --no-cache-dir -r /workspace/requirements.txt

# Copy the rest of the application files
COPY ./app /workspace/app

# Set the environment variable to make sure internal modules load cleanly
ENV PYTHONPATH=/workspace

# Default command for the image (will be overwritten explicitly by the celery_worker service)
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]