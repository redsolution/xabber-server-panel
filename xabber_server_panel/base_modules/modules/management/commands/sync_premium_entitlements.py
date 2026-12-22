from django.core.management.base import BaseCommand

from xabber_server_panel.base_modules.modules.premium import sync_premium_entitlements


class Command(BaseCommand):
    help = 'Synchronize premium plugin entitlements from Xabber Services.'

    def handle(self, *args, **options):
        entitlements = sync_premium_entitlements()
        self.stdout.write(self.style.SUCCESS(
            'Synchronized {} premium plugin entitlements.'.format(len(entitlements))
        ))
