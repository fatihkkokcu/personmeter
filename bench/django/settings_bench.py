"""Baseline ölçümü için production'a yakın Django ayarları.

`settings_production` AWS S3 zorunlu tuttuğu için doğrudan kullanılamıyor.
Burada production'daki performansı etkileyen her şey aynen korunur
(DEBUG=False, PostgreSQL, CONN_MAX_AGE tanımsız, CACHES tanımsız, WhiteNoise
manifest storage); yalnızca medya yerel diskten servis edilir ve HTTPS
yönlendirmesi kapalıdır. Sadece yerel bench ortamı içindir.
"""

import os

from personmeter.settings_base import *  # noqa: F403,F401

DEBUG = False
SECRET_KEY = "bench-only-not-a-secret"
ALLOWED_HOSTS = ["*"]

DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.postgresql",
        "NAME": os.environ["DB_NAME"],
        "USER": os.environ["DB_USER"],
        "PASSWORD": os.environ["DB_PASSWORD"],
        "HOST": os.environ["DB_HOST"],
        "PORT": os.environ["DB_PORT"],
    }
}

STORAGES = {
    "default": {
        "BACKEND": "django.core.files.storage.FileSystemStorage",
    },
    "staticfiles": {
        "BACKEND": "whitenoise.storage.CompressedManifestStaticFilesStorage",
    },
}
WHITENOISE_MAX_AGE = 31536000

ROOT_URLCONF = "urls_bench"
