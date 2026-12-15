from django.http import HttpRequest, JsonResponse


def healthz(request: HttpRequest) -> JsonResponse:
    """Liveness probe: the process is up and serving."""
    return JsonResponse({"status": "ok"})
