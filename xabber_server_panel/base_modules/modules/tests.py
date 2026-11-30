from django.db import IntegrityError, transaction
from django.test import TestCase

from xabber_server_panel.base_modules.modules.models import (
    PluginReleaseNotification,
)


class PluginReleaseNotificationTests(TestCase):

    def test_new_notification_is_pending_and_has_no_attempts(self):
        notification = PluginReleaseNotification.objects.create(
            plugin_name='gallery',
            version='5.12.5',
            track='free',
            recipient_jid='admin@example.com',
        )

        self.assertEqual(
            notification.status,
            PluginReleaseNotification.STATUS_PENDING,
        )
        self.assertEqual(notification.attempts, 0)
        self.assertEqual(notification.last_error, '')
        self.assertIsNone(notification.sent_at)

    def test_release_and_recipient_combination_is_unique(self):
        values = {
            'plugin_name': 'gallery',
            'version': '5.12.5',
            'track': 'free',
            'recipient_jid': 'admin@example.com',
        }
        PluginReleaseNotification.objects.create(**values)

        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                PluginReleaseNotification.objects.create(**values)

    def test_same_release_can_be_queued_for_another_recipient(self):
        values = {
            'plugin_name': 'gallery',
            'version': '5.12.5',
            'track': 'free',
        }
        PluginReleaseNotification.objects.create(
            recipient_jid='first@example.com',
            **values
        )
        PluginReleaseNotification.objects.create(
            recipient_jid='second@example.com',
            **values
        )

        self.assertEqual(PluginReleaseNotification.objects.count(), 2)
