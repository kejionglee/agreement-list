# Build frontend
FROM node:24.18.1-alpine AS frontend
WORKDIR /app/frontend
COPY frontend/package.json frontend/package-lock.json* ./
RUN npm ci
COPY frontend/ .
ARG MAPS_BROWSER_VALUE=""
RUN VITE_GOOGLE_MAPS_API_KEY="${MAPS_BROWSER_VALUE}" npm run build

# Backend + serve
FROM python:3.12-slim
WORKDIR /app

# Legacy Word conversion runs with macros disabled, no network, and resource limits.
RUN apt-get update && apt-get install -y --no-install-recommends libreoffice-writer libseccomp2 fonts-liberation \
    && rm -rf /var/lib/apt/lists/*

COPY backend/requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY backend/ ./backend/
COPY --from=frontend /app/frontend/dist /app/static

RUN addgroup --system app && adduser --system --ingroup app app && chown -R app:app /app

ENV STATIC_DIR=/app/static
ENV PYTHONPATH=/app/backend
ENV PORT=8080

EXPOSE 8080

USER app

CMD ["sh", "-c", "exec uvicorn app.main:app --host 0.0.0.0 --port ${PORT}"]
