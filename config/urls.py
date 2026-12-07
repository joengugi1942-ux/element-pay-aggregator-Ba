from django.urls import include, path

from payments.openapi import schema, swagger_ui


urlpatterns = [
    path("api/docs/", swagger_ui, name="swagger-ui"),
    path("api/schema/", schema, name="openapi-schema"),
    path("api/v1/", include("payments.urls")),
]
