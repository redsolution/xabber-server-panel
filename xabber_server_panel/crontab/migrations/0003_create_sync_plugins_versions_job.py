from django.db import migrations


COMMAND = 'sync_plugins_versions'


def create_sync_plugins_versions_job(apps, schema_editor):
    cron_job = apps.get_model('crontab', 'CronJob')
    cron_job.objects.update_or_create(
        command=COMMAND,
        type='built_in_job',
        defaults={
            'schedule': '*/15 * * * *',
            'active': False,
        },
    )


def delete_sync_plugins_versions_job(apps, schema_editor):
    cron_job = apps.get_model('crontab', 'CronJob')
    cron_job.objects.filter(
        command=COMMAND,
        type='built_in_job',
    ).delete()


class Migration(migrations.Migration):

    dependencies = [
        ('crontab', '0002_create_base_cronjobs'),
    ]

    operations = [
        migrations.RunPython(
            create_sync_plugins_versions_job,
            reverse_code=delete_sync_plugins_versions_job,
        ),
    ]
