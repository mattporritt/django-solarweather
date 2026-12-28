# syntax=docker/dockerfile:1
# Static files are portable. Run Node natively even in cross-platform builds.
FROM --platform=$BUILDPLATFORM node:22-slim AS frontend
WORKDIR /src
COPY package.json package-lock.json ./
RUN npm ci --ignore-scripts --no-fund --no-audit
COPY solarweather/staticfiles/scss ./solarweather/staticfiles/scss
COPY solarweather/staticfiles/jssrc ./solarweather/staticfiles/jssrc
RUN npm run build

FROM python:3.13-slim
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    HOME=/app \
    CACHE_DIR=/app/.cache
WORKDIR /app
COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt \
    && groupadd --gid 10001 solarweather \
    && useradd --uid 10001 --gid solarweather --home-dir /app --no-create-home solarweather \
    && install -d -o solarweather -g solarweather /app/.cache
COPY manage.py ./
COPY solar ./solar
COPY solarweather ./solarweather
COPY system ./system
COPY weather ./weather
COPY docker/poll-inverter.py ./docker/
COPY --from=frontend /src/frontend-dist ./frontend-dist
RUN DJANGO_SECRET_KEY=collectstatic-build-only python manage.py collectstatic --noinput

USER solarweather
EXPOSE 8000
CMD ["gunicorn", "--bind", "0.0.0.0:8000", "solarweather.wsgi:application"]
