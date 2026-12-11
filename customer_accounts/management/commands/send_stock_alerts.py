from django.core.management.base import BaseCommand

from customer_accounts.flow import login_config
from customer_accounts.models import DeliveryStatus, StockAlert
from customer_accounts.stock_alerts import send_stock_alert


class Command(BaseCommand):
    help = "Отправить ожидающие уведомления о поступлении."

    def add_arguments(self, parser):
        parser.add_argument("--retry-rejected", action="store_true", help="Повторить отправки, явно отклонённые сервисом.")

    def handle(self, *args, **options):
        config = login_config()
        if config is None:
            return
        status = DeliveryStatus.REJECTED if options["retry_rejected"] else DeliveryStatus.PENDING
        pending = StockAlert.objects.filter(delivery_status=status).order_by("pk").values_list("pk", flat=True)
        for alert_id in pending.iterator():
            send_stock_alert(alert_id, config=config, expected_status=status)
