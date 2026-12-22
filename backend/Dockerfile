FROM python:3.11-slim

WORKDIR /app

# Install system dependencies including Tesseract OCR for document processing
RUN apt-get update && apt-get install -y \
    tesseract-ocr \
    libgl1 \
    libglib2.0-0 \
    && rm -rf /var/lib/apt/lists/*

# Copy backend requirements and install Python dependencies
COPY backend/requirements.txt ./requirements.txt
RUN pip install --no-cache-dir -r requirements.txt

# Copy the entire project repository into the container workspace
COPY . .

EXPOSE 8080

# Run Uvicorn using the standard backend package path and Cloud Run port
CMD ["sh", "-c", "uvicorn backend.main:app --host 0.0.0.0 --port ${PORT:-8080}"]