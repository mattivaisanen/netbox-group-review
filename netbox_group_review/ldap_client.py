"""
Reading Active Directory over LDAP. Read-only: nothing here writes to the
directory.

The parse_* functions turn raw LDAP values (bytes) into Python values. They
do not need a directory, so the tests cover them directly.
"""
import re
import ssl
import uuid
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from datetime import timezone as dt_timezone

from django.core.exceptions import ImproperlyConfigured
from netbox.plugins.utils import get_plugin_config

APP = 'netbox_group_review'

# userAccountControl flag: the account is disabled.
UAC_ACCOUNTDISABLE = 0x0002

# Windows FILETIME: 100-nanosecond intervals since 1601-01-01 UTC.
FILETIME_EPOCH = datetime(1601, 1, 1, tzinfo=dt_timezone.utc)
# accountExpires uses these two values for "never".
FILETIME_NEVER = (0, 0x7FFFFFFFFFFFFFFF)

GROUP_ATTRIBUTES = ['objectGUID', 'distinguishedName', 'cn', 'sAMAccountName', 'description', 'whenCreated']
ACCOUNT_ATTRIBUTES = [
    'objectGUID', 'distinguishedName', 'objectClass', 'sAMAccountName', 'displayName', 'userPrincipalName', 'mail',
    'description', 'userAccountControl', 'whenCreated', 'lastLogonTimestamp', 'pwdLastSet', 'accountExpires',
]


class DirectoryError(Exception):
    """The directory could not be reached or read."""


#
# Parsing raw values
#

def _first(raw, name):
    """The first raw value of an attribute, or None. Attribute names are case-insensitive."""
    for key, values in raw.items():
        if key.lower() == name.lower() and values:
            return values[0]
    return None


def _all(raw, name):
    for key, values in raw.items():
        if key.lower() == name.lower():
            return list(values)
    return []


def parse_text(value):
    if value is None:
        return ''
    return value.decode('utf-8', errors='replace') if isinstance(value, bytes) else str(value)


def parse_guid(value):
    """objectGUID is 16 bytes in Microsoft's little-endian layout."""
    if not value or len(value) != 16:
        return None
    return uuid.UUID(bytes_le=bytes(value))


def parse_generalized_time(value):
    """whenCreated, e.g. b'20190502101500.0Z'."""
    text = parse_text(value)
    match = re.match(r'^(\d{14})', text)
    if not match:
        return None
    return datetime.strptime(match.group(1), '%Y%m%d%H%M%S').replace(tzinfo=dt_timezone.utc)


def parse_filetime(value):
    """lastLogonTimestamp, pwdLastSet and accountExpires. 0 or 'never' gives None."""
    text = parse_text(value).strip()
    if not text.lstrip('-').isdigit():
        return None
    ticks = int(text)
    if ticks in FILETIME_NEVER or ticks < 0:
        return None
    try:
        return FILETIME_EPOCH + timedelta(microseconds=ticks // 10)
    except OverflowError:
        return None


def parse_enabled(value):
    """True/False from userAccountControl, None when the attribute is missing (e.g. groups)."""
    text = parse_text(value).strip()
    if not text.lstrip('-').isdigit():
        return None
    return not (int(text) & UAC_ACCOUNTDISABLE)


def parse_account_type(object_classes):
    classes = {parse_text(value).lower() for value in object_classes}
    # A computer object is also of class "user", so check it first.
    if 'computer' in classes:
        return 'computer'
    if 'user' in classes or 'inetorgperson' in classes:
        return 'user'
    if 'group' in classes:
        return 'group'
    return 'other'


def parse_member_metadata(values):
    """
    msDS-ReplValueMetaData of a group: one XML document per linked value.
    Returns {member DN (lowercase): datetime added} for the current members.

    ftimeCreated is when the value was (last) added. Values removed but not
    yet garbage-collected have a real ftimeDeleted and are skipped. Members
    added before the forest supported linked-value replication have no
    metadata and are not in the result.
    """
    result = {}
    for value in values:
        text = parse_text(value).replace('\x00', '').strip()
        if not text:
            continue
        try:
            root = ET.fromstring(text)
        except ET.ParseError:
            continue
        if (root.findtext('pszAttributeName') or '').lower() != 'member':
            continue
        dn = root.findtext('pszObjectDn') or ''
        deleted = root.findtext('ftimeDeleted') or ''
        created = root.findtext('ftimeCreated') or ''
        if not dn or not deleted.startswith('1601-'):
            continue
        try:
            added = datetime.strptime(created[:19], '%Y-%m-%dT%H:%M:%S').replace(tzinfo=dt_timezone.utc)
        except ValueError:
            continue
        if added.year > 1601:
            result[dn.lower()] = added
    return result


@dataclass
class GroupEntry:
    object_guid: uuid.UUID
    distinguished_name: str
    name: str
    description: str
    when_created: datetime | None


@dataclass
class AccountEntry:
    distinguished_name: str
    object_guid: uuid.UUID | None = None
    account_type: str = 'other'
    sam_account_name: str = ''
    display_name: str = ''
    user_principal_name: str = ''
    email: str = ''
    description: str = ''
    enabled: bool | None = None
    when_created: datetime | None = None
    last_logon: datetime | None = None
    password_last_set: datetime | None = None
    account_expires: datetime | None = None


@dataclass
class GroupMembers:
    accounts: list = field(default_factory=list)
    # {member DN (lowercase): datetime added}, from replication metadata.
    added: dict = field(default_factory=dict)
    # Whether msDS-ReplValueMetaData could be read at all.
    metadata_available: bool = False


def parse_group(dn, raw):
    guid = parse_guid(_first(raw, 'objectGUID'))
    if guid is None:
        return None
    return GroupEntry(
        object_guid=guid,
        distinguished_name=parse_text(_first(raw, 'distinguishedName')) or dn,
        name=parse_text(_first(raw, 'sAMAccountName')) or parse_text(_first(raw, 'cn')) or dn,
        description=parse_text(_first(raw, 'description')),
        when_created=parse_generalized_time(_first(raw, 'whenCreated')),
    )


def parse_account(dn, raw):
    return AccountEntry(
        distinguished_name=parse_text(_first(raw, 'distinguishedName')) or dn,
        object_guid=parse_guid(_first(raw, 'objectGUID')),
        account_type=parse_account_type(_all(raw, 'objectClass')),
        sam_account_name=parse_text(_first(raw, 'sAMAccountName')),
        display_name=parse_text(_first(raw, 'displayName')),
        user_principal_name=parse_text(_first(raw, 'userPrincipalName')),
        email=parse_text(_first(raw, 'mail')),
        description=parse_text(_first(raw, 'description')),
        enabled=parse_enabled(_first(raw, 'userAccountControl')),
        when_created=parse_generalized_time(_first(raw, 'whenCreated')),
        last_logon=parse_filetime(_first(raw, 'lastLogonTimestamp')),
        password_last_set=parse_filetime(_first(raw, 'pwdLastSet')),
        account_expires=parse_filetime(_first(raw, 'accountExpires')),
    )


#
# Talking to the directory
#

def _setting(name):
    return get_plugin_config(APP, name)


def is_configured():
    return bool(_setting('server_uri') and _setting('group_base_dn'))


class Directory:
    """
    A read-only connection to Active Directory. Use as a context manager:

        with Directory() as directory:
            groups = directory.groups()
    """

    def __init__(self):
        if not is_configured():
            raise ImproperlyConfigured(
                'Set server_uri and group_base_dn in PLUGINS_CONFIG["netbox_group_review"].'
            )
        self.connection = None

    def __enter__(self):
        # Imported here so that NetBox starts even if ldap3 is missing.
        import ldap3
        from ldap3.core.exceptions import LDAPException

        tls = ldap3.Tls(
            validate=ssl.CERT_REQUIRED,
            ca_certs_file=_setting('ca_cert_file') or None,
        )
        server = ldap3.Server(
            _setting('server_uri'), tls=tls, get_info=ldap3.NONE, connect_timeout=_setting('timeout'),
        )
        try:
            # auto_range is off: ranged attributes are read explicitly in _read_ranged().
            self.connection = ldap3.Connection(
                server, user=_setting('bind_dn') or None, password=_setting('bind_password') or None,
                receive_timeout=_setting('timeout'), auto_range=False, read_only=True, raise_exceptions=True,
            )
            self.connection.open()
            if _setting('start_tls'):
                self.connection.start_tls()
            self.connection.bind()
        except LDAPException as error:
            raise DirectoryError(f'Cannot connect to {_setting("server_uri")}: {error}') from error
        return self

    def __exit__(self, *exc):
        if self.connection is not None:
            self.connection.unbind()

    def _search(self, base, search_filter, attributes, scope=None):
        """Paged search. Yields (dn, raw_attributes) for every entry."""
        import ldap3
        from ldap3.core.exceptions import LDAPException

        try:
            entries = self.connection.extend.standard.paged_search(
                search_base=base, search_filter=search_filter, search_scope=scope or ldap3.SUBTREE,
                attributes=attributes, paged_size=500, generator=True,
            )
            for entry in entries:
                if entry.get('type') == 'searchResEntry':
                    yield entry['dn'], entry['raw_attributes']
        except LDAPException as error:
            raise DirectoryError(f'Search under {base} failed: {error}') from error

    def _read_ranged(self, dn, attribute):
        """
        All values of a multi-valued attribute. AD returns large ones
        (member, msDS-ReplValueMetaData) in ranges of 1500 values.
        """
        import ldap3
        from ldap3.core.exceptions import LDAPException

        values, low = [], 0
        while True:
            try:
                self.connection.search(dn, '(objectClass=*)', ldap3.BASE, attributes=[f'{attribute};range={low}-*'])
            except LDAPException as error:
                raise DirectoryError(f'Reading {attribute} of {dn} failed: {error}') from error
            if not self.connection.response:
                return values
            raw = self.connection.response[0].get('raw_attributes', {})
            # The returned key is "attribute;range=low-high", or just
            # "attribute" when all values fit in one answer.
            key = next((k for k in raw if k.lower().split(';')[0] == attribute.lower()), None)
            if key is None:
                return values
            values.extend(raw[key])
            high = key.partition(';range=')[2].partition('-')[2]
            if not high or high == '*':
                return values
            low = int(high) + 1

    def groups(self):
        """Every group under group_base_dn matching group_filter."""
        for dn, raw in self._search(_setting('group_base_dn'), _setting('group_filter'), GROUP_ATTRIBUTES):
            group = parse_group(dn, raw)
            if group is not None:
                yield group

    def group_members(self, group_dn):
        """Direct members of one group, with the date each was added when AD records it."""
        import ldap3
        from ldap3.utils.conv import escape_filter_chars

        result = GroupMembers()
        member_dns = [parse_text(v) for v in self._read_ranged(group_dn, 'member')]
        try:
            metadata = self._read_ranged(group_dn, 'msDS-ReplValueMetaData')
            result.metadata_available = bool(metadata)
            result.added = parse_member_metadata(metadata)
        except DirectoryError:
            # Not readable with this account or not AD: fall back to first-seen dates.
            pass

        # Most members in one search; the rest (e.g. outside user_base_dn)
        # one by one.
        base = _setting('user_base_dn') or _setting('group_base_dn')
        found = {}
        search_filter = f'(memberOf={escape_filter_chars(group_dn)})'
        for dn, raw in self._search(base, search_filter, ACCOUNT_ATTRIBUTES):
            account = parse_account(dn, raw)
            found[account.distinguished_name.lower()] = account
        for dn in member_dns:
            if dn.lower() in found:
                continue
            # Kept by its DN alone if it cannot be read (e.g. another domain).
            account = AccountEntry(distinguished_name=dn)
            try:
                for entry_dn, raw in self._search(dn, '(objectClass=*)', ACCOUNT_ATTRIBUTES, scope=ldap3.BASE):
                    account = parse_account(entry_dn, raw)
            except DirectoryError:
                pass
            found[dn.lower()] = account

        # Only the group's own member list counts; the memberOf search can
        # be a little behind on a busy directory.
        result.accounts = [found[dn.lower()] for dn in member_dns if dn.lower() in found]
        return result
