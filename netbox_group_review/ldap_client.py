"""
Reading Active Directory over LDAP with python-ldap. Read-only: the code
only binds and searches, nothing here writes to the directory.

The parse_* functions turn raw LDAP values (bytes) into Python values. They
do not need a directory, so the tests cover them directly.
"""
import logging
import re
import uuid
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from datetime import timezone as dt_timezone

from django.core.exceptions import ImproperlyConfigured
from netbox.plugins.utils import get_plugin_config

APP = 'netbox_group_review'

logger = logging.getLogger('netbox_group_review.ldap')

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


def _base_dns(name):
    """A base DN setting as a list: one DN or a list of DNs."""
    value = _setting(name) or []
    if not value and name == 'base_dn':
        # The setting's name before 0.1.0; still read so old configurations work.
        value = _setting('group_base_dn') or []
    return [value] if isinstance(value, str) else [dn for dn in value if dn]


def _ldap_message(error):
    """
    A readable message from a python-ldap error. Those carry a dict with
    'desc', and often 'info' and 'errno'. "Can't contact LDAP server" covers
    both network and TLS failures, so a hint is added.
    """
    import os

    details = error.args[0] if error.args and isinstance(error.args[0], dict) else {}
    parts = [details.get('desc'), details.get('info')]
    if details.get('errno'):
        parts.append(os.strerror(details['errno']))
    message = ': '.join(part for part in parts if part and part != '(unknown error code)') or str(error)
    if type(error).__name__ == 'SERVER_DOWN':
        message += (
            ' (Check the host name and port in server_uri. With ldaps:// or start_tls the server certificate'
            ' must be trusted (ca_cert_file) and match the host name.)'
        )
    return message


# Where Linux distributions keep the system CA bundle.
SYSTEM_CA_FILES = (
    '/etc/ssl/certs/ca-certificates.crt',  # Debian, Ubuntu
    '/etc/pki/tls/certs/ca-bundle.crt',  # RHEL, Fedora
    '/etc/ssl/ca-bundle.pem',  # SUSE
    '/etc/ssl/cert.pem',  # Alpine
)


def system_ca_file():
    """The system's CA bundle, the one OpenSSL trusts, or None if not found."""
    import os
    import ssl

    paths = ssl.get_default_verify_paths()
    for path in (paths.cafile, paths.openssl_cafile, *SYSTEM_CA_FILES):
        if path and os.path.isfile(path):
            return path
    return None


def server_uris():
    """
    server_uri as libldap takes it: one URI, or several separated by spaces.
    libldap tries them in order until one answers, so a list of domain
    controllers gives failover while each is verified by its own name.
    """
    value = _setting('server_uri') or ''
    return value if isinstance(value, str) else ' '.join(uri for uri in value if uri)


def config_problems():
    """What keeps the plugin from reaching AD, as messages for the admin. Empty when all is set."""
    problems = []
    if not server_uris():
        problems.append('server_uri is not set.')
    if not _base_dns('base_dn'):
        problems.append('base_dn is not set.')
    try:
        import ldap  # noqa: F401
    except ImportError:
        problems.append('python-ldap is not installed in NetBox\'s Python environment.')
    return problems


def tls_unverified():
    """True when the server certificate is not checked (tls_verify off)."""
    return _setting('tls_verify') is False


def is_configured():
    return not config_problems()


class ReadOnlyConnection:
    """
    Wraps a python-ldap connection and lets through only the calls this
    plugin needs to read. Any write call (add, modify, delete, rename,
    password change) raises AttributeError before it reaches AD.
    """
    ALLOWED = ('search_ext', 'result3', 'search_s', 'unbind_s')

    def __init__(self, connection):
        self._connection = connection

    def __getattr__(self, name):
        if name not in self.ALLOWED:
            raise AttributeError(f'{name} is not allowed: the AD connection is read-only.')
        return getattr(self._connection, name)


class Directory:
    """
    A connection to Active Directory, used only to bind and search. Use as a
    context manager:

        with Directory() as directory:
            groups, more = directory.find_groups('admins')
    """

    # Entries per page in paged searches. AD's default limit is 1000.
    PAGE_SIZE = 500

    def __init__(self):
        if not is_configured():
            raise ImproperlyConfigured(
                'AD connection (PLUGINS_CONFIG["netbox_group_review"]): ' + ' '.join(config_problems())
            )
        self.connection = None

    def __enter__(self):
        # Imported here so that NetBox starts even if python-ldap is missing.
        import ldap

        try:
            connection = ldap.initialize(server_uris())
            connection.set_option(ldap.OPT_PROTOCOL_VERSION, 3)
            # AD returns referrals to other partitions; following them needs
            # credentials for those servers, so they are skipped.
            connection.set_option(ldap.OPT_REFERRALS, 0)
            connection.set_option(ldap.OPT_NETWORK_TIMEOUT, _setting('timeout'))
            connection.set_option(ldap.OPT_TIMEOUT, _setting('timeout'))
            # Verify the server certificate, unless tls_verify is turned off.
            if _setting('tls_verify') is False:
                logger.warning('tls_verify is off: the AD server certificate is not checked.')
                connection.set_option(ldap.OPT_X_TLS_REQUIRE_CERT, ldap.OPT_X_TLS_NEVER)
            else:
                connection.set_option(ldap.OPT_X_TLS_REQUIRE_CERT, ldap.OPT_X_TLS_DEMAND)
            # libldap does not always use the same CA store as OpenSSL, so
            # it is given the CA file explicitly.
            ca_file = _setting('ca_cert_file') or system_ca_file()
            if ca_file:
                connection.set_option(ldap.OPT_X_TLS_CACERTFILE, ca_file)
            # Applies the TLS options above; must come after them.
            connection.set_option(ldap.OPT_X_TLS_NEWCTX, 0)
            if _setting('start_tls'):
                connection.start_tls_s()
            connection.simple_bind_s(_setting('bind_dn') or '', _setting('bind_password') or '')
        except ldap.LDAPError as error:
            raise DirectoryError(f'Cannot connect to {server_uris()}: {_ldap_message(error)}') from error
        self.connection = ReadOnlyConnection(connection)
        return self

    def __exit__(self, *exc):
        if self.connection is not None:
            self.connection.unbind_s()

    def _search(self, base, search_filter, attributes, scope=None):
        """Paged search. Yields (dn, raw attributes) for every entry."""
        import ldap
        from ldap.controls import SimplePagedResultsControl

        page = SimplePagedResultsControl(True, size=self.PAGE_SIZE, cookie='')
        try:
            while True:
                message_id = self.connection.search_ext(
                    base, ldap.SCOPE_SUBTREE if scope is None else scope, search_filter, attributes,
                    serverctrls=[page],
                )
                _, entries, _, controls = self.connection.result3(message_id)
                for dn, raw in entries:
                    # Referrals come back without a DN.
                    if dn is not None:
                        yield dn, raw
                cookie = next(
                    (c.cookie for c in controls if c.controlType == SimplePagedResultsControl.controlType), None,
                )
                if not cookie:
                    return
                page.cookie = cookie
        except ldap.LDAPError as error:
            raise DirectoryError(f'Search under {base} failed: {_ldap_message(error)}') from error

    def _read_ranged(self, dn, attribute):
        """
        All values of a multi-valued attribute. AD returns large ones
        (member, msDS-ReplValueMetaData) in ranges of 1500 values.
        """
        import ldap

        values, low = [], 0
        while True:
            try:
                result = self.connection.search_s(
                    dn, ldap.SCOPE_BASE, '(objectClass=*)', [f'{attribute};range={low}-*'],
                )
            except ldap.LDAPError as error:
                raise DirectoryError(f'Reading {attribute} of {dn} failed: {_ldap_message(error)}') from error
            if not result:
                return values
            raw = result[0][1]
            # The returned key is "attribute;range=low-high", or just
            # "attribute" when all values fit in one answer.
            key = next((k for k in raw if k.lower().split(';')[0] == attribute.lower()), None)
            if key is None and low == 0:
                # Servers other than AD may not know ranges: read it whole.
                return self._read_whole(dn, attribute)
            if key is None:
                return values
            values.extend(raw[key])
            high = key.partition(';range=')[2].partition('-')[2]
            if not high or high == '*':
                return values
            low = int(high) + 1

    def _read_whole(self, dn, attribute):
        import ldap

        try:
            result = self.connection.search_s(dn, ldap.SCOPE_BASE, '(objectClass=*)', [attribute])
        except ldap.LDAPError as error:
            raise DirectoryError(f'Reading {attribute} of {dn} failed: {_ldap_message(error)}') from error
        raw = result[0][1] if result else {}
        return next((list(v) for k, v in raw.items() if k.lower() == attribute.lower()), [])

    def find_groups(self, text, limit=None):
        """
        Groups whose name or description contains the text, at most `limit`
        (default: the search_limit setting). Returns (groups, more): `more`
        is True when there were more matches than shown.
        """
        from ldap.filter import escape_filter_chars

        limit = limit or _setting('search_limit')
        text = escape_filter_chars(text.strip())
        search_filter = (
            f'(&{_setting("group_filter")}'
            f'(|(cn=*{text}*)(sAMAccountName=*{text}*)(description=*{text}*)))'
        )
        found = {}
        for base in _base_dns('base_dn'):
            for dn, raw in self._search(base, search_filter, GROUP_ATTRIBUTES):
                group = parse_group(dn, raw)
                # Base DNs may overlap; each group once.
                if group is not None:
                    found.setdefault(group.object_guid, group)
                if len(found) > limit:
                    break
            if len(found) > limit:
                break
        groups = sorted(found.values(), key=lambda group: group.name.lower())
        return groups[:limit], len(groups) > limit

    def group_by_guid(self, guid):
        """One group by its objectGUID, wherever it is now; None if it is gone."""
        # A binary value in a filter is written byte by byte as \xx.
        value = ''.join(f'\\{byte:02x}' for byte in guid.bytes_le)
        search_filter = f'(&{_setting("group_filter")}(objectGUID={value}))'
        for base in _base_dns('base_dn'):
            for dn, raw in self._search(base, search_filter, GROUP_ATTRIBUTES):
                group = parse_group(dn, raw)
                if group is not None:
                    return group
        return None

    def group_members(self, group_dn):
        """Direct members of one group, with the date each was added when AD records it."""
        import ldap
        from ldap.filter import escape_filter_chars

        result = GroupMembers()
        member_dns = [parse_text(v) for v in self._read_ranged(group_dn, 'member')]
        try:
            metadata = self._read_ranged(group_dn, 'msDS-ReplValueMetaData')
            result.metadata_available = bool(metadata)
            result.added = parse_member_metadata(metadata)
        except DirectoryError:
            # Not readable with this account or not AD: fall back to first-seen dates.
            pass

        # Most members in one search per base DN; the rest (e.g. outside the
        # user base DNs) one by one.
        found = {}
        search_filter = f'(memberOf={escape_filter_chars(group_dn)})'
        for base in _base_dns('user_base_dn') or _base_dns('base_dn'):
            for dn, raw in self._search(base, search_filter, ACCOUNT_ATTRIBUTES):
                account = parse_account(dn, raw)
                found[account.distinguished_name.lower()] = account
        for dn in member_dns:
            if dn.lower() in found:
                continue
            # Kept by its DN alone if it cannot be read (e.g. another domain).
            account = AccountEntry(distinguished_name=dn)
            try:
                for entry_dn, raw in self._search(dn, '(objectClass=*)', ACCOUNT_ATTRIBUTES, scope=ldap.SCOPE_BASE):
                    account = parse_account(entry_dn, raw)
            except DirectoryError:
                pass
            found[dn.lower()] = account

        # Only the group's own member list counts; the memberOf search can
        # be a little behind on a busy directory.
        result.accounts = [found[dn.lower()] for dn in member_dns if dn.lower() in found]
        return result
