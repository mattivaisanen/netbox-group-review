"""Parsing of raw LDAP values. Needs no directory."""
import uuid
from datetime import datetime, timezone
from unittest import mock

from django.test import SimpleTestCase

from netbox_group_review import ldap_client as ldap

META = (
    '<DS_REPL_VALUE_META_DATA><pszAttributeName>member</pszAttributeName>'
    '<pszObjectDn>{dn}</pszObjectDn><ftimeDeleted>{deleted}</ftimeDeleted>'
    '<ftimeCreated>{created}</ftimeCreated></DS_REPL_VALUE_META_DATA>\x00'
)


class ParsingTest(SimpleTestCase):

    def test_guid_is_little_endian(self):
        guid = uuid.uuid4()
        self.assertEqual(ldap.parse_guid(guid.bytes_le), guid)
        self.assertIsNone(ldap.parse_guid(b'short'))

    def test_generalized_time(self):
        self.assertEqual(
            ldap.parse_generalized_time(b'20190502101500.0Z'), datetime(2019, 5, 2, 10, 15, tzinfo=timezone.utc),
        )
        self.assertIsNone(ldap.parse_generalized_time(b''))

    def test_filetime(self):
        # 2020-01-01 00:00:00 UTC
        self.assertEqual(ldap.parse_filetime(b'132223104000000000'), datetime(2020, 1, 1, tzinfo=timezone.utc))
        self.assertIsNone(ldap.parse_filetime(b'0'))
        self.assertIsNone(ldap.parse_filetime(b'9223372036854775807'))
        self.assertIsNone(ldap.parse_filetime(None))

    def test_enabled(self):
        self.assertTrue(ldap.parse_enabled(b'512'))
        self.assertFalse(ldap.parse_enabled(b'514'))
        self.assertIsNone(ldap.parse_enabled(None))

    def test_account_type(self):
        self.assertEqual(ldap.parse_account_type([b'top', b'person', b'user', b'computer']), 'computer')
        self.assertEqual(ldap.parse_account_type([b'top', b'person', b'user']), 'user')
        self.assertEqual(ldap.parse_account_type([b'top', b'group']), 'group')
        self.assertEqual(ldap.parse_account_type([b'foreignSecurityPrincipal']), 'other')

    def test_member_metadata(self):
        values = [
            META.format(dn='CN=Alice,OU=Staff,DC=example,DC=org', deleted='1601-01-01T00:00:00Z',
                        created='2021-03-04T05:06:07Z').encode(),
            # Removed but not yet garbage-collected: skipped.
            META.format(dn='CN=Bob,OU=Staff,DC=example,DC=org', deleted='2022-01-01T00:00:00Z',
                        created='2020-01-01T00:00:00Z').encode(),
            b'not xml',
        ]
        result = ldap.parse_member_metadata(values)
        self.assertEqual(result, {
            'cn=alice,ou=staff,dc=example,dc=org': datetime(2021, 3, 4, 5, 6, 7, tzinfo=timezone.utc),
        })

    def test_account(self):
        guid = uuid.uuid4()
        account = ldap.parse_account('CN=Alice,DC=example,DC=org', {
            'objectGUID': [guid.bytes_le],
            'objectClass': [b'top', b'person', b'user'],
            'sAMAccountName': [b'alice'],
            'userAccountControl': [b'514'],
            'lastLogonTimestamp': [b'0'],
        })
        self.assertEqual(account.object_guid, guid)
        self.assertEqual(account.sam_account_name, 'alice')
        self.assertEqual(account.account_type, 'user')
        self.assertFalse(account.enabled)
        self.assertIsNone(account.last_logon)


class FakeConnection:
    """Answers ranged reads the way AD does: at most `page` values per answer."""

    def __init__(self, values, page):
        self.values, self.page = values, page

    def search_s(self, dn, scope, search_filter, attributes):
        name, _, wanted = attributes[0].partition(';range=')
        low = int(wanted.split('-')[0])
        chunk = self.values[low:low + self.page]
        high = '*' if low + self.page >= len(self.values) else str(low + self.page - 1)
        return [(dn, {f'{name};range={low}-{high}': chunk})]


class RangedReadTest(SimpleTestCase):

    def test_reads_all_ranges(self):
        directory = ldap.Directory.__new__(ldap.Directory)
        values = [f'CN=user{i}'.encode() for i in range(3200)]
        directory.connection = FakeConnection(values, page=1500)
        self.assertEqual(directory._read_ranged('CN=group', 'member'), values)


class BaseDNTest(SimpleTestCase):

    def test_groups_from_several_base_dns_once_each(self):
        guid = uuid.uuid4()
        raw = {'objectGUID': [guid.bytes_le], 'sAMAccountName': [b'Admins']}
        settings = {
            'base_dn': ['OU=A,DC=example,DC=org', 'DC=example,DC=org'], 'group_filter': '(objectClass=group)',
            'search_limit': 50,
        }
        directory = ldap.Directory.__new__(ldap.Directory)
        searched = []

        def search(base, search_filter, attributes, scope=None):
            searched.append(base)
            return [('CN=Admins,OU=A,DC=example,DC=org', raw)]

        with mock.patch.object(ldap, '_setting', settings.get), mock.patch.object(directory, '_search', search):
            groups, more = directory.find_groups('adm')
        self.assertEqual(searched, settings['base_dn'])
        # Both bases contain the group; it is listed once.
        self.assertEqual([group.name for group in groups], ['Admins'])
        self.assertFalse(more)

    def test_search_text_is_escaped(self):
        settings = {'base_dn': 'DC=example,DC=org', 'group_filter': '(objectClass=group)', 'search_limit': 50}
        directory = ldap.Directory.__new__(ldap.Directory)
        filters = []

        def search(base, search_filter, attributes, scope=None):
            filters.append(search_filter)
            return []

        with mock.patch.object(ldap, '_setting', settings.get), mock.patch.object(directory, '_search', search):
            directory.find_groups('a*)(b')
            directory.group_by_guid(uuid.UUID('01020304-0506-0708-090a-0b0c0d0e0f10'))
        self.assertIn(r'(cn=*a\2a\29\28b*)', filters[0])
        # objectGUID bytes are little-endian in the first three fields.
        self.assertIn(r'(objectGUID=\04\03\02\01\06\05\08\07\09\0a', filters[1])


class ReadOnlyConnectionTest(SimpleTestCase):

    def test_write_calls_are_refused(self):
        connection = ldap.ReadOnlyConnection(mock.Mock())
        connection.search_s('DC=example,DC=org', 0, '(objectClass=*)', [])
        for name in ('add_s', 'modify_s', 'delete_s', 'modrdn_s', 'rename_s', 'passwd_s', 'add_ext', 'modify_ext'):
            with self.subTest(name=name), self.assertRaises(AttributeError):
                getattr(connection, name)


class ErrorMessageTest(SimpleTestCase):

    def test_server_down_gives_a_hint(self):
        import ldap as python_ldap

        error = python_ldap.SERVER_DOWN({
            'desc': "Can't contact LDAP server", 'info': '(unknown error code)', 'errno': 104,
        })
        message = ldap._ldap_message(error)
        self.assertIn("Can't contact LDAP server", message)
        self.assertNotIn('unknown error code', message)
        self.assertIn('ca_cert_file', message)


class SystemCATest(SimpleTestCase):

    def test_finds_an_existing_bundle(self):
        with mock.patch('os.path.isfile', side_effect=lambda path: path == '/etc/pki/tls/certs/ca-bundle.crt'), \
                mock.patch('ssl.get_default_verify_paths') as paths:
            paths.return_value.cafile = None
            paths.return_value.openssl_cafile = '/usr/lib/ssl/cert.pem'
            self.assertEqual(ldap.system_ca_file(), '/etc/pki/tls/certs/ca-bundle.crt')


class ServerURITest(SimpleTestCase):

    def test_list_of_servers(self):
        settings = {'server_uri': ['ldaps://dc01.example.org', 'ldaps://dc02.example.org']}
        with mock.patch.object(ldap, '_setting', settings.get):
            self.assertEqual(ldap.server_uris(), 'ldaps://dc01.example.org ldaps://dc02.example.org')
