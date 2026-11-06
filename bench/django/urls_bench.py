"""Production URL'leri + yerel medya servisi (production'da medya S3'ten geliyordu)."""

from django.conf import settings
from django.urls import re_path
from django.views.static import serve

from personmeter.urls import urlpatterns as base_urlpatterns

urlpatterns = base_urlpatterns + [
    re_path(r"^media/(?P<path>.*)$", serve, {"document_root": settings.MEDIA_ROOT}),
]
