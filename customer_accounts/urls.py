from django.urls import path

from . import delivery_views, link_views, order_views, stock_alert_views, views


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
    path("cart/delivery/", delivery_views.delivery, name="delivery"),
    path("cart/delivery/confirmed/<uuid:confirmation_id>/", delivery_views.confirmed, name="delivery_confirmed"),
    path("cart/delivery/confirmed/<uuid:confirmation_id>/order/", order_views.create, name="create_order"),
    path("account/orders/", order_views.history, name="order_history"),
    path("account/orders/<int:order_id>/", order_views.detail, name="order_detail"),
    path("account/orders/<int:order_id>/cancel/", order_views.cancel, name="cancel_order"),
    path("account/orders/<int:order_id>/support/", order_views.ask_support, name="ask_order_support"),
    path("cart/delivery/map/", delivery_views.widget, name="delivery_map"),
    path("cart/lines/<int:line_id>/resolve/", views.resolve_cart_line, name="resolve_cart_line"),
    path("cart/add/<int:variant_id>/", views.add, name="add"),
    path("cart/additions/<uuid:addition_id>/", views.addition_page, name="addition"),
    path("cart/additions/<uuid:addition_id>/email/", views.send_email_code, name="send_email"),
    path("cart/additions/<uuid:addition_id>/confirm/", views.confirm, name="confirm"),
    path("cart/additions/<uuid:addition_id>/register/", views.register, name="register"),
    path("stock-alerts/variants/<int:variant_id>/", stock_alert_views.start, name="stock_alert_start"),
    path("stock-alerts/requests/<uuid:request_id>/", stock_alert_views.request_page, name="stock_alert_request"),
    path("stock-alerts/requests/<uuid:request_id>/confirm/", stock_alert_views.confirm, name="stock_alert_confirm"),
    path("stock-alerts/unsubscribe/<uuid:alert_id>/", stock_alert_views.unsubscribe, name="stock_alert_unsubscribe"),
    path("customer/telegram/start/", views.telegram_start, name="telegram_start"),
]
