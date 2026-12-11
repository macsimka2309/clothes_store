from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from smtplib import SMTPRecipientsRefused
from threading import Barrier, Event
from unittest.mock import Mock, patch
from uuid import uuid4

from django.core import mail
from django.core.exceptions import ValidationError
from django.db import close_old_connections, connection
from django.test import TestCase, TransactionTestCase
from django.utils import timezone

from .delivery import CodeDelivery
from .models import CodeChannel, DeliveryStatus, VerificationCode
from .verification import CodePolicy, issue_code, verify_code


POLICY = CodePolicy(lifetime=timedelta(minutes=5), max_attempts=3)


class CodeTests(TestCase):
    def setUp(self):
        self.telegram = Mock(return_value=True)
        self.delivery = CodeDelivery(mail.get_connection(), "store@example.test", self.telegram)
        self.intent = uuid4()

    def request_data(self, channel=CodeChannel.EMAIL, recipient="buyer@example.test"):
        return {
            "request_id": uuid4(), "intent_id": self.intent, "channel": channel, "recipient": recipient,
        }

    def issue(self, data):
        return issue_code(**data, policy=POLICY, delivery=self.delivery)

    @patch("customer_accounts.verification.secrets.randbelow", side_effect=[123456, 654321])
    def test_email_and_telegram_codes_are_independent_and_one_time(self, random_number):
        email = self.request_data(recipient="buyer@EXAMPLE.TEST")
        telegram = self.request_data(CodeChannel.TELEGRAM, "12345678")
        email_challenge = self.issue(email)
        telegram_challenge = self.issue(telegram)
        self.assertEqual(email_challenge.delivery_status, DeliveryStatus.ACCEPTED)
        self.assertEqual(telegram_challenge.delivery_status, DeliveryStatus.ACCEPTED)
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(mail.outbox[0].to, ["buyer@example.test"])
        self.assertIn("123456", mail.outbox[0].body)
        self.telegram.assert_called_once_with(chat_id=12345678, text="Ваш одноразовый код для магазина: 654321")
        self.assertNotEqual(email_challenge.recipient_digest, email["recipient"])
        self.assertNotEqual(email_challenge.code_digest, "123456")

        self.assertFalse(verify_code(**{**email, "intent_id": uuid4()}, code="123456"))
        self.assertFalse(verify_code(**{**email, "recipient": "other@example.test"}, code="123456"))
        self.assertFalse(verify_code(**telegram, code="123456"))
        self.assertTrue(verify_code(**{**email, "recipient": "buyer@example.test"}, code="123456"))
        self.assertFalse(verify_code(**email, code="123456"))
        self.assertIsNone(VerificationCode.objects.get(pk=telegram_challenge.pk).verified_at)
        self.assertTrue(verify_code(**telegram, code="654321"))
        self.assertFalse(verify_code(**telegram, code="654321"))
        self.assertEqual(VerificationCode.objects.filter(intent_id=self.intent, code_digest="").count(), 2)

    @patch("customer_accounts.verification.secrets.randbelow", return_value=12345)
    def test_expired_code_and_attempt_limit(self, random_number):
        data = self.request_data()
        challenge = self.issue(data)
        for _ in range(POLICY.max_attempts):
            self.assertFalse(verify_code(**data, code="111111"))
        self.assertFalse(verify_code(**data, code="012345"))
        challenge.refresh_from_db()
        self.assertEqual(challenge.attempts_left, 0)

        data = self.request_data()
        challenge = self.issue(data)
        VerificationCode.objects.filter(pk=challenge.pk).update(expires_at=timezone.now())
        self.assertFalse(verify_code(**data, code="012345"))

    @patch("customer_accounts.verification.secrets.randbelow", return_value=111111)
    def test_definite_rejection_disables_confirmation(self, random_number):
        self.telegram.return_value = False
        data = self.request_data(CodeChannel.TELEGRAM, "12345678")
        self.assertEqual(self.issue(data).delivery_status, DeliveryStatus.REJECTED)
        self.assertFalse(verify_code(**data, code="111111"))

    def test_timeout_keeps_uncertain_status_and_does_not_repeat_send(self):
        def accepted_before_response(**kwargs):
            raise TimeoutError("Test response timeout")

        self.telegram.side_effect = accepted_before_response
        data = self.request_data(CodeChannel.TELEGRAM, "12345678")
        self.assertEqual(self.issue(data).delivery_status, DeliveryStatus.UNKNOWN)
        self.assertEqual(self.issue(data).delivery_status, DeliveryStatus.UNKNOWN)
        self.telegram.assert_called_once()
        received_code = self.telegram.call_args.kwargs["text"].rsplit(" ", 1)[1]
        self.assertTrue(verify_code(**data, code=received_code))
        with self.assertRaises(ValidationError):
            self.issue({**data, "recipient": "22222222"})

    def test_email_timeout_and_repeated_issue(self):
        connection = Mock()
        connection.send_messages.side_effect = TimeoutError
        self.delivery = CodeDelivery(connection, "store@example.test", self.telegram)
        data = self.request_data()
        self.assertEqual(self.issue(data).delivery_status, DeliveryStatus.UNKNOWN)
        self.assertEqual(self.issue(data).delivery_status, DeliveryStatus.UNKNOWN)
        connection.send_messages.assert_called_once()
        self.telegram.assert_not_called()

    def test_smtp_recipient_rejection_is_distinguished_from_timeout(self):
        connection = Mock()
        connection.send_messages.side_effect = SMTPRecipientsRefused({"buyer@example.test": (550, b"Rejected")})
        self.delivery = CodeDelivery(connection, "store@example.test", self.telegram)
        self.assertEqual(self.issue(self.request_data()).delivery_status, DeliveryStatus.REJECTED)

    def test_telegram_requires_a_private_chat_identifier(self):
        for invalid in ("@buyer", "-100123456", "0", "9999999999999999"):
            with self.subTest(invalid=invalid), self.assertRaises(ValidationError):
                self.issue(self.request_data(CodeChannel.TELEGRAM, invalid))
        self.telegram.assert_not_called()


class ConcurrentCodeTests(TransactionTestCase):
    def setUp(self):
        self.data = {
            "request_id": uuid4(), "intent_id": uuid4(),
            "channel": CodeChannel.TELEGRAM, "recipient": "12345678",
        }

    @staticmethod
    def in_thread(action):
        close_old_connections()
        try:
            return action()
        finally:
            connection.close()

    def test_in_progress_send_is_not_repeated_and_code_is_consumed_once(self):
        sending = Event()
        release = Event()
        confirmed = Barrier(2, timeout=5)

        def send(**kwargs):
            sending.set()
            return release.wait(timeout=5)

        sender = Mock(side_effect=send)
        delivery = CodeDelivery(mail.get_connection(), "store@example.test", sender)

        def issue():
            return issue_code(**self.data, policy=POLICY, delivery=delivery).delivery_status

        with ThreadPoolExecutor(max_workers=2) as pool:
            first = pool.submit(self.in_thread, issue)
            try:
                self.assertTrue(sending.wait(timeout=5))
                self.assertEqual(pool.submit(self.in_thread, issue).result(timeout=5), DeliveryStatus.PENDING)
            finally:
                release.set()
            self.assertEqual(first.result(timeout=5), DeliveryStatus.ACCEPTED)
        sender.assert_called_once()
        code = sender.call_args.kwargs["text"].rsplit(" ", 1)[1]

        def confirm():
            confirmed.wait()
            return verify_code(**self.data, code=code)

        with ThreadPoolExecutor(max_workers=2) as pool:
            results = [pool.submit(self.in_thread, confirm) for _ in range(2)]
            self.assertCountEqual([future.result(timeout=5) for future in results], [False, True])
