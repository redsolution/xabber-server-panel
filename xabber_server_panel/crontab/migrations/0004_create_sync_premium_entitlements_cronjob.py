from django.db import migrations


COMMAND = 'sync_premium_entitlements'


def create_sync_premium_entitlements_cronjob(apps, schema_editor):
    cron_job = apps.get_model('crontab', 'CronJob')
    cron_job.objects.update_or_create(
        command=COMMAND,
        type='built_in_job',
        defaults={
            'schedule': '0 */6 * * *',
            'active': False,
        },
    )


def delete_sync_premium_entitlements_cronjob(apps, schema_editor):
    cron_job = apps.get_model('crontab', 'CronJob')
    cron_job.objects.filter(
        command=COMMAND,
        type='built_in_job',
    ).delete()


class Migration(migrations.Migration):

    dependencies = [
        ('crontab', '0003_create_sync_plugins_versions_job'),
    ]

    operations = [
        migrations.RunPython(
            create_sync_premium_entitlements_cronjob,
            reverse_code=delete_sync_premium_entitlements_cronjob,
        ),
    ]
