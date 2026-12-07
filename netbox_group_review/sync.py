"""
Copies groups, members and membership dates from Active Directory into
NetBox. Read-only towards the directory.

- Groups are added one by one, found by name in AD ("Add from AD"). AD
  can hold thousands of groups; only the added ones are kept and synced.
- Each sync re-reads the added groups by objectGUID (renames, moves) and
  the members of those under review.
- A membership that disappears from AD is kept with removed_at set. This
  is how a removal decided in a review is confirmed.

Rows are saved only when their data changed. Sync writes are system
writes (see system_writes()): they are not entered in NetBox's change log
under the user who started the sync, and they skip the approval gating of
netbox-change-approval when that plugin is installed.
"""
import logging
from contextlib import contextmanager, nullcontext
from dataclasses import dataclass, field

from django.db import transaction
from django.utils import timezone
from netbox.context import current_request

from .choices import MemberSinceSourceChoices
from .ldap_client import Directory
from .models import ADAccount, ADGroup, GroupMembership

logger = logging.getLogger('netbox_group_review.sync')

ACCOUNT_FIELDS = (
    'object_guid', 'distinguished_name', 'account_type', 'sam_account_name', 'display_name', 'user_principal_name',
    'email', 'description', 'enabled', 'when_created', 'last_logon', 'password_last_set', 'account_expires',
)


@dataclass
class SyncResult:
    groups_added: int = 0
    groups_updated: int = 0
    groups_missing: int = 0
    members_added: int = 0
    members_removed: int = 0
    errors: list = field(default_factory=list)

    def __str__(self):
        text = (
            f'{self.groups_added} groups added, {self.groups_updated} updated, {self.groups_missing} no longer in AD; '
            f'{self.members_added} memberships added, {self.members_removed} removed'
        )
        if self.errors:
            text += f'; {len(self.errors)} errors'
        return text


def _approval_bypass():
    """
    netbox-change-approval gates every NetBox model save, and a save with no
    user always needs approval. Its applying_change flag is what it sets
    itself while writing an approved change; with it set, gating lets the
    write through. A null context when that plugin isn't installed.
    """
    try:
        from netbox_change_approval.context import applying_change_on
    except ImportError:
        return nullcontext()
    return applying_change_on()


@contextmanager
def system_writes():
    """Run the enclosed writes as the system, not as the current web request's
    user, and without approval gating."""
    token = current_request.set(None)
    try:
        with _approval_bypass():
            yield
    finally:
        current_request.reset(token)


def _apply(obj, values):
    """Set the values on obj. True if any of them changed."""
    changed = False
    for name, value in values.items():
        if getattr(obj, name) != value:
            setattr(obj, name, value)
            changed = True
    return changed


def _group_values(entry):
    return {
        'name': entry.name[:256],
        'distinguished_name': entry.distinguished_name[:1024],
        'description': entry.description[:1024],
        'when_created': entry.when_created,
        'in_directory': True,
    }


def refresh_groups(directory, groups, result):
    """
    Re-read the given groups by objectGUID: picks up renames and moves
    between OUs, and flags groups deleted from AD.
    """
    now = timezone.now()
    for group in groups:
        entry = directory.group_by_guid(group.object_guid)
        if entry is None:
            if group.in_directory:
                group.in_directory = False
                group.save()
                result.groups_missing += 1
            continue
        if _apply(group, _group_values(entry)):
            group.save()
            result.groups_updated += 1
        ADGroup.objects.filter(pk=group.pk).update(last_synced=now)


def add_groups(entries, **settings):
    """
    Add groups found on the "Add from AD" page and read their members.
    `settings` are review settings for new groups (e.g. reviewer).
    Returns (groups, SyncResult).
    """
    result = SyncResult()
    now = timezone.now()
    groups = []
    with Directory() as directory, system_writes():
        for entry in entries:
            group = ADGroup.objects.filter(object_guid=entry.object_guid).first()
            if group is None:
                group = ADGroup(object_guid=entry.object_guid, review_enabled=True, **settings)
                result.groups_added += 1
            _apply(group, _group_values(entry))
            group.last_synced = now
            group.save()
            groups.append(group)
        for group in groups:
            if group.review_enabled:
                try:
                    sync_group_members(group, directory, result)
                except Exception as error:
                    logger.exception('Syncing members of %s failed', group)
                    result.errors.append(f'{group}: {error}')
    return groups, result


def _save_account(entry):
    """Create or update the ADAccount for a directory entry."""
    values = {name: getattr(entry, name) for name in ACCOUNT_FIELDS}
    # Cut text to the column sizes.
    for name, value in values.items():
        if isinstance(value, str):
            values[name] = value[:ADAccount._meta.get_field(name).max_length]
    if entry.object_guid:
        account = ADAccount.objects.filter(object_guid=entry.object_guid).first()
    else:
        # Members that could not be read are matched by DN.
        account = ADAccount.objects.filter(
            object_guid__isnull=True, distinguished_name__iexact=entry.distinguished_name,
        ).first()
    if account is None:
        account = ADAccount(**values)
        account.save()
    elif _apply(account, values):
        account.save()
    return account


@transaction.atomic
def sync_group_members(group, directory, result):
    """Read the members of one group and update its memberships."""
    now = timezone.now()
    members = directory.group_members(group.distinguished_name)

    current = {m.account_id: m for m in group.memberships.filter(removed_at__isnull=True)}
    seen_accounts = set()
    for entry in members.accounts:
        account = _save_account(entry)
        seen_accounts.add(account.pk)
        added = members.added.get(entry.distinguished_name.lower())
        membership = current.get(account.pk)
        if membership is None:
            # Without replication metadata, the first sync that sees it is the best date there is.
            source = MemberSinceSourceChoices.DIRECTORY if added else MemberSinceSourceChoices.FIRST_SEEN
            GroupMembership.objects.create(
                group=group, account=account, member_since=added or now, member_since_source=source,
                first_seen=now, last_seen=now,
            )
            result.members_added += 1
        elif added and (membership.member_since_source != MemberSinceSourceChoices.DIRECTORY
                        or membership.member_since != added):
            # Metadata became readable, or the member was removed and added back in AD.
            membership.member_since = added
            membership.member_since_source = MemberSinceSourceChoices.DIRECTORY
            membership.save()

    ADAccount.objects.filter(pk__in=seen_accounts).update(last_synced=now)
    GroupMembership.objects.filter(group=group, removed_at__isnull=True, account_id__in=seen_accounts).update(
        last_seen=now,
    )
    for account_id, membership in current.items():
        if account_id not in seen_accounts:
            membership.removed_at = now
            membership.save()
            result.members_removed += 1

    group.members_synced = now
    group.save(update_fields=['members_synced'])
    return members


def sync_all(groups=None, refresh=True):
    """
    Refresh the groups added to NetBox (or only the given ones) and read the
    members of those under review. Returns a SyncResult. Errors in one
    group are logged and the others still sync.
    """
    result = SyncResult()
    if groups is None:
        groups = ADGroup.objects.all()
    with Directory() as directory, system_writes():
        if refresh:
            refresh_groups(directory, groups, result)
        for group in groups:
            group.refresh_from_db()
            if not (group.review_enabled and group.in_directory):
                continue
            try:
                sync_group_members(group, directory, result)
            except Exception as error:
                logger.exception('Syncing members of %s failed', group)
                result.errors.append(f'{group}: {error}')
    return result
