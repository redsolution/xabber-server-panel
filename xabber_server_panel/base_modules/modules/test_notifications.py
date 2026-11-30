import subprocess
from unittest.mock import Mock, patch

from django.conf import settings
from django.test import TestCase

from xabber_server_panel.base_modules.config.models import Module
from xabber_server_panel.base_modules.modules.models import (
    PluginReleaseNotification,
)
from xabber_server_panel.base_modules.modules.notifications import (
    DELIVERY_TIMEOUT_SECONDS,
    deliver_queued_plugin_notifications,
    send_plugin_release_notification,
)


class PluginNotificationDeliveryTests(TestCase):

    def setUp(self):
        self.module = Module.objects.create(
            name='gallery',
            verbose_name='Media Gallery',
            version='24.10',
            track='free',
        )
        self.notification = PluginReleaseNotification.objects.create(
            plugin_name='gallery',
            version='24.10.1',
            track='paid',
            recipient_jid='admin@example.com',
        )

    @patch(
        'xabber_server_panel.base_modules.modules.notifications.subprocess.run'
    )
    def test_successful_delivery_uses_domain_sender_and_marks_sent(
            self, run):
        run.return_value = Mock(returncode=0, stderr='')

        delivered = send_plugin_release_notification(self.notification)

        self.assertTrue(delivered)
        self.notification.refresh_from_db()
        self.assertEqual(
            self.notification.status,
            PluginReleaseNotification.STATUS_SENT,
        )
        self.assertIsNotNone(self.notification.sent_at)
        self.assertEqual(self.notification.attempts, 0)
        command = run.call_args.args[0]
        self.assertEqual(command[:5], [
            settings.XMPP_SERVER_CTL,
            'send_message',
            'chat',
            'example.com',
            'admin@example.com',
        ])
        self.assertEqual(command[5], 'Plugin update available')
        self.assertIn('Media Gallery has a new compatible release.', command[6])
        self.assertIn('Installed: 24.10 (free)', command[6])
        self.assertIn('Available: 24.10.1 (paid)', command[6])
        self.assertEqual(
            run.call_args.kwargs,
            {
                'capture_output': True,
                'text': True,
                'timeout': DELIVERY_TIMEOUT_SECONDS,
                'check': False,
            },
        )

    @patch(
        'xabber_server_panel.base_modules.modules.notifications.logger.warning'
    )
    @patch(
        'xabber_server_panel.base_modules.modules.notifications.subprocess.run'
    )
    def test_failed_delivery_is_saved_for_retry(self, run, warning):
        run.return_value = Mock(returncode=1, stderr='temporary failure')

        delivered = send_plugin_release_notification(self.notification)

        self.assertFalse(delivered)
        self.notification.refresh_from_db()
        self.assertEqual(
            self.notification.status,
            PluginReleaseNotification.STATUS_FAILED,
        )
        self.assertEqual(self.notification.attempts, 1)
        self.assertEqual(self.notification.last_error, 'temporary failure')
        warning.assert_called_once()

    @patch(
        'xabber_server_panel.base_modules.modules.notifications.logger.warning'
    )
    @patch(
        'xabber_server_panel.base_modules.modules.notifications.subprocess.run'
    )
    def test_timeout_is_a_failed_attempt(self, run, warning):
        run.side_effect = subprocess.TimeoutExpired('ejabberdctl', 10)

        delivered = send_plugin_release_notification(self.notification)

        self.assertFalse(delivered)
        self.notification.refresh_from_db()
        self.assertEqual(self.notification.attempts, 1)
        self.assertIn('timed out', self.notification.last_error)
        warning.assert_called_once()

    @patch(
        'xabber_server_panel.base_modules.modules.notifications.logger.error'
    )
    @patch(
        'xabber_server_panel.base_modules.modules.notifications.subprocess.run'
    )
    def test_fifth_failure_stops_retry_and_truncates_error(
            self, run, error):
        self.notification.attempts = 4
        self.notification.save(update_fields=['attempts'])
        run.return_value = Mock(returncode=1, stderr='x' * 2501)

        delivered = send_plugin_release_notification(self.notification)

        self.assertFalse(delivered)
        self.notification.refresh_from_db()
        self.assertEqual(self.notification.attempts, 5)
        self.assertEqual(len(self.notification.last_error), 2000)
        error.assert_called_once()

    @patch(
        'xabber_server_panel.base_modules.modules.notifications.'
        'send_plugin_release_notification',
        return_value=True,
    )
    def test_delivery_skips_records_after_five_failures(self, send):
        self.notification.status = PluginReleaseNotification.STATUS_FAILED
        self.notification.attempts = 5
        self.notification.save(update_fields=['status', 'attempts'])
        retryable = PluginReleaseNotification.objects.create(
            plugin_name='gallery',
            version='24.10.2',
            track='free',
            recipient_jid='second@example.com',
            status=PluginReleaseNotification.STATUS_FAILED,
            attempts=4,
        )

        result = deliver_queued_plugin_notifications()

        self.assertEqual(result, {'sent': 1, 'failed': 0})
        send.assert_called_once_with(retryable)

    @patch(
        'xabber_server_panel.base_modules.modules.notifications.subprocess.run'
    )
    def test_invalid_recipient_jid_does_not_start_subprocess(self, run):
        self.notification.recipient_jid = 'invalid'
        self.notification.save(update_fields=['recipient_jid'])

        delivered = send_plugin_release_notification(self.notification)

        self.assertFalse(delivered)
        run.assert_not_called()
        self.notification.refresh_from_db()
        self.assertEqual(self.notification.attempts, 1)
