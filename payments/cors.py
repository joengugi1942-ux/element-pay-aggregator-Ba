from django.conf import settings
from django.http import HttpResponse


class FrontendCorsMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if request.method == "OPTIONS" and self._is_allowed(request):
            response = HttpResponse(status=204)
        else:
            response = self.get_response(request)
        return self._add_headers(request, response)

    def _is_allowed(self, request):
        origin = request.headers.get("Origin", "").rstrip("/")
        allowed_origin = settings.ELEMENTPAY_FRONTEND_ORIGIN.rstrip("/")
        return bool(origin and allowed_origin and origin == allowed_origin)

    def _add_headers(self, request, response):
        response.headers.setdefault("Vary", "Origin")
        if self._is_allowed(request):
            response.headers["Access-Control-Allow-Origin"] = settings.ELEMENTPAY_FRONTEND_ORIGIN.rstrip("/")
            response.headers["Access-Control-Allow-Methods"] = "GET, POST, OPTIONS"
            response.headers["Access-Control-Allow-Headers"] = (
                "Content-Type, Authorization, X-API-Key"
            )
            response.headers["Access-Control-Max-Age"] = "600"
        return response
