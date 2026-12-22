from unittest.mock import patch

from django.test import TestCase

from xabber_server_panel.crontab.models import CronJob
from xabber_server_panel.installation.utils import activate_base_cronjobs


class SyncPluginsVersionsCronJobTests(TestCase):

    def test_built_in_job_is_created_disabled(self):
        job = CronJob.objects.get(
            command='sync_plugins_versions',
            type='built_in_job',
        )

        self.assertFalse(job.active)
        self.assertEqual(job.schedule, '*/15 * * * *')
        self.assertEqual(
            job.get_job(),
            (
                '*/15 * * * *',
                'django.core.management.call_command',
                ['sync_plugins_versions'],
                {},
            ),
        )

    @patch('django.db.models.signals.post_save.send')
    def test_activate_base_cronjobs_includes_sync_job(self, send):
        activate_base_cronjobs()

        job = CronJob.objects.get(
            command='sync_plugins_versions',
            type='built_in_job',
        )
        self.assertTrue(job.active)
        self.assertFalse(
            CronJob.objects.filter(type='built_in_job', active=False).exists()
        )
        send.assert_called_once()


class SyncPremiumEntitlementsCronJobTests(TestCase):

    def test_built_in_job_is_created_disabled(self):
        job = CronJob.objects.get(
            command='sync_premium_entitlements',
            type='built_in_job',
        )

        self.assertFalse(job.active)
        self.assertEqual(job.schedule, '0 */6 * * *')
        self.assertEqual(
            job.get_job(),
            (
                '0 */6 * * *',
                'django.core.management.call_command',
                ['sync_premium_entitlements'],
                {},
            ),
        )
