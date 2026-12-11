from django.core.management.base import BaseCommand

from customer_accounts.flow import login_config
from customer_accounts.models import DeliveryStatus, TrackingNotification
from customer_accounts.shipping import send_tracking_notification


class Command(BaseCommand):
    help = "Отправить ожидающие уведомления с трек-номерами СДЭК."

    def handle(self, *args, **options):
        config = login_config()
        if config is None:
            return
        pending = TrackingNotification.objects.filter(
            status=DeliveryStatus.PENDING,
        ).order_by("pk").values_list("order_id", flat=True)
        for order_id in pending.iterator():
            send_tracking_notification(order_id, config=config)
