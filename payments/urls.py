from django.urls import path

from . import views


urlpatterns = [
    path("health/", views.health, name="health"),
    path("auth/register/", views.register, name="register"),
    path("auth/verify-email/", views.verify_email, name="verify-email"),
    path("auth/resend-verification/", views.resend_verification, name="resend-verification"),
    path("auth/login/", views.login, name="login"),
    path("auth/logout/", views.logout, name="logout"),
    path("orders/<uuid:order_id>/", views.order_detail, name="order-detail"),
    path("onramp/", views.create_onramp, name="create-onramp"),
    path("offramp/", views.create_offramp, name="create-offramp"),
    path("callbacks/stk/", views.stk_callback, name="stk-callback"),
    path("callbacks/b2c/result/", views.b2c_result_callback, name="b2c-result"),
    path("callbacks/b2c/timeout/", views.b2c_timeout_callback, name="b2c-timeout"),
]
