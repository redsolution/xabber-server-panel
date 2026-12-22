from datetime import datetime, timedelta, timezone

import jwt
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from django.test import SimpleTestCase, override_settings

from xabber_server_panel.base_modules.config.utils import add_premium_disco_comments
from xabber_server_panel.base_modules.modules.premium import validate_premium_entitlements


class PremiumEntitlementTests(SimpleTestCase):
    def setUp(self):
        private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        self.private_key = private_key.private_bytes(
            encoding=serialization.Encoding.PEM,
            format=serialization.PrivateFormat.PKCS8,
            encryption_algorithm=serialization.NoEncryption(),
        )
        self.public_key = private_key.public_key().public_bytes(
            encoding=serialization.Encoding.PEM,
            format=serialization.PublicFormat.SubjectPublicKeyInfo,
        )
        self.exp = int((datetime.now(timezone.utc) + timedelta(hours=1)).timestamp())

    @override_settings(XABBER_SERVICES_LICENSE_ISSUER='accounts.xabber.com')
    def test_validates_short_plugin_id_and_nested_token(self):
        nested = jwt.encode(
            {'pluginId': 'example_plugin', 'exp': self.exp},
            self.private_key,
            algorithm='RS256',
        )
        outer = jwt.encode(
            {
                'iss': 'accounts.xabber.com',
                'exp': self.exp,
                'type': 'license_key',
                'serverEntitlements': [{
                    'premium': True,
                    'plugins': [{
                        'pluginId': 'example_plugin',
                        'expires': self.exp,
                        'jwt': nested,
                    }],
                }],
            },
            self.private_key,
            algorithm='RS256',
        )

        self.assertEqual(
            validate_premium_entitlements(outer, self.public_key),
            [{
                'uri': 'urn:xabber:plugins:example_plugin',
                'jwt': nested,
                'expires': self.exp,
            }],
        )

    @override_settings(XABBER_SERVICES_LICENSE_ISSUER='accounts.xabber.com')
    def test_drops_nested_token_with_mismatched_plugin_id(self):
        nested = jwt.encode(
            {'pluginId': 'another_plugin', 'exp': self.exp},
            self.private_key,
            algorithm='RS256',
        )
        outer = jwt.encode(
            {
                'iss': 'accounts.xabber.com',
                'exp': self.exp,
                'type': 'license_key',
                'serverEntitlements': [{
                    'premium': True,
                    'plugins': [{
                        'pluginId': 'example_plugin',
                        'expires': self.exp,
                        'jwt': nested,
                    }],
                }],
            },
            self.private_key,
            algorithm='RS256',
        )

        self.assertEqual(validate_premium_entitlements(outer, self.public_key), [])

    def test_renders_only_yaml_comments_below_mod_disco(self):
        config = '      mod_disco: {}\n      mod_ping: {}\n'
        result = add_premium_disco_comments(config, [{
            'uri': 'urn:xabber:plugins:example_plugin',
            'jwt': 'header.payload.signature',
            'expires': self.exp,
        }], level=3)

        self.assertIn('      # premium plugin: urn:xabber:plugins:example_plugin\n', result)
        self.assertIn('      # premium plugin jwt: header.payload.signature\n', result)
        self.assertNotIn('plugin_entitlements:', result)
