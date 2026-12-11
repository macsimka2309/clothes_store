from django.urls import path

from . import link_views, views


app_name = "customer_accounts"
urlpatterns = [
    path("account/", link_views.account, name="account"),
    path("account/link/", link_views.start_link, name="start_link"),
    path("account/link/<uuid:link_id>/", link_views.link_page, name="link"),
    path("account/link/<uuid:link_id>/email/", link_views.send_link_email, name="send_link_email"),
    path("account/link/<uuid:link_id>/confirm/<str:channel>/", link_views.confirm_link_channel, name="confirm_link"),
    path("account/link/<uuid:link_id>/finish/", link_views.finish_link, name="finish_link"),
    path("cart/", views.cart, name="cart"),
    path("cart/checkout/", views.checkout, name="checkout"),
    path("cart/lines/<int:line_id>/resolve/", views.resolve_cart_line, name="resolve_cart_line"),
    path("cart/add/<int:variant_id>/", views.add, name="add"),
    path("cart/additions/<uuid:addition_id>/", views.addition_page, name="addition"),
    path("cart/additions/<uuid:addition_id>/email/", views.send_email_code, name="send_email"),
    path("cart/additions/<uuid:addition_id>/confirm/", views.confirm, name="confirm"),
    path("cart/additions/<uuid:addition_id>/register/", views.register, name="register"),
    path("customer/telegram/start/", views.telegram_start, name="telegram_start"),
]
