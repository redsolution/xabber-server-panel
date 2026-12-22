import yaml

from django.test import SimpleTestCase

from xabber_server_panel.base_modules.config.utils import add_disco_server_info


class DiscoServerInfoRenderingTests(SimpleTestCase):
    def test_renders_disco_urls_as_mod_disco_server_info(self):
        result = add_disco_server_info(
            '      mod_disco: {}\n      mod_ping: {}\n',
            [{
                'modules': ['mod_disco'],
                'name': 'urn:xabber:http:url:mediagallery',
                'urls': ['https://gallery.dev.xabber.com/api/'],
            }],
            level=3,
        )

        self.assertEqual(
            yaml.safe_load(result),
            {
                'mod_disco': {
                    'server_info': [{
                        'modules': ['mod_disco'],
                        'name': 'urn:xabber:http:url:mediagallery',
                        'urls': ['https://gallery.dev.xabber.com/api/'],
                    }],
                },
                'mod_ping': {},
            },
        )
