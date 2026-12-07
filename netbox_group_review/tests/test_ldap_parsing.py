"""Parsing of raw LDAP values. Needs no directory."""
import uuid
from datetime import datetime, timezone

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
        self.values, self.page, self.response = values, page, []

    def search(self, dn, search_filter, scope, attributes):
        name, _, wanted = attributes[0].partition(';range=')
        low = int(wanted.split('-')[0])
        chunk = self.values[low:low + self.page]
        high = '*' if low + self.page >= len(self.values) else str(low + self.page - 1)
        self.response = [{'raw_attributes': {f'{name};range={low}-{high}': chunk}}]


class RangedReadTest(SimpleTestCase):

    def test_reads_all_ranges(self):
        directory = ldap.Directory.__new__(ldap.Directory)
        values = [f'CN=user{i}'.encode() for i in range(3200)]
        directory.connection = FakeConnection(values, page=1500)
        self.assertEqual(directory._read_ranged('CN=group', 'member'), values)
