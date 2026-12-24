from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('config', '0007_module_refresh_token'),
    ]

    operations = [
        migrations.AddField(
            model_name='module',
            name='jwt',
            field=models.TextField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name='module',
            name='expires',
            field=models.DateTimeField(blank=True, null=True),
        ),
    ]
