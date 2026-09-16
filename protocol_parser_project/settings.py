import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
SECRET_KEY = "dev-secret-key"
DEBUG = True
ALLOWED_HOSTS = []

INSTALLED_APPS = [
    "django.contrib.staticfiles",
    "geocoder",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "django.middleware.common.CommonMiddleware",
]

ROOT_URLCONF = "protocol_parser_project.urls"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [BASE_DIR / "templates"],
        "APP_DIRS": True,
        "OPTIONS": {"context_processors": ["django.template.context_processors.request"]},
    }
]

WSGI_APPLICATION = "protocol_parser_project.wsgi.application"

STATIC_URL = "/static/"
STATICFILES_DIRS = [BASE_DIR / "static"]

# Upload / export paths
MEDIA_ROOT = BASE_DIR / "media"
MEDIA_URL = "/media/"
os.makedirs(MEDIA_ROOT, exist_ok=True)

# API / app defaults — can be overridden in environment or settings
API_BASE_URL = "http://www.zhangsan.com:9000"
# Updated authentication path to match provided API: /upms/auth/login
API_AUTH_PATH = "/upms/auth/login"
API_GEOCODE_PATH = "/vms/tianditu/reverseGeocoder"
APP_ID = "200"
DEFAULT_TENANT_ID = 0

# Worker / retry defaults
DEFAULT_MAX_WORKERS = 4
DEFAULT_MAX_RETRIES = 3
DEFAULT_INTERVAL = 0
TIMEOUT = 10
