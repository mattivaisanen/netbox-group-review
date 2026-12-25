"""
Sync and the review workflow, against a fake directory. Also opens every
page once, so template errors show up here.
"""
import uuid
from datetime import datetime, timezone
from unittest import mock

from core.models import ObjectChange
from django.core.exceptions import ValidationError
from django.test import RequestFactory, TestCase, override_settings
from django.urls import reverse
from netbox.context import current_request
from users.models import User

from netbox_group_review import campaigns, sync
from netbox_group_review.choices import CampaignStatusChoices, DecisionChoices, MemberSinceSourceChoices
from netbox_group_review.ldap_client import AccountEntry, GroupEntry, GroupMembers
from netbox_group_review.models import ADGroup, GroupMembership, ReviewCampaign

GROUP_DN = 'CN=Firewall Admins,OU=Groups,DC=example,DC=org'
ADDED = datetime(2021, 6, 1, tzinfo=timezone.utc)


def account(name, **kwargs):
    return AccountEntry(
        distinguished_name=f'CN={name},OU=Staff,DC=example,DC=org', object_guid=uuid.uuid5(uuid.NAMESPACE_DNS, name),
        account_type='user', sam_account_name=name, enabled=True,
        when_created=datetime(2019, 1, 1, tzinfo=timezone.utc), **kwargs,
    )


class FakeDirectory:
    """Stands in for ldap_client.Directory."""
    groups_list = []
    members = GroupMembers()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        pass

    def find_groups(self, text, limit=None):
        return [group for group in self.groups_list if text.lower() in group.name.lower()], False

    def group_by_guid(self, guid):
        return next((group for group in self.groups_list if group.object_guid == guid), None)

    def group_members(self, dn):
        return self.members


class ReviewTest(TestCase):

    @classmethod
    def setUpTestData(cls):
        cls.admin = User.objects.create_superuser('admin', password='x')
        cls.reviewer = User.objects.create_user('carol', password='x')

    def setUp(self):
        FakeDirectory.groups_list = [GroupEntry(
            object_guid=uuid.uuid4(), distinguished_name=GROUP_DN, name='Firewall Admins', description='',
            when_created=None,
        )]
        FakeDirectory.members = GroupMembers(
            accounts=[account('alice'), account('bob'), account('carol')],
            added={'cn=alice,ou=staff,dc=example,dc=org': ADDED},
            metadata_available=True,
        )
        patcher = mock.patch.object(sync, 'Directory', FakeDirectory)
        patcher.start()
        self.addCleanup(patcher.stop)

    def _add(self, **settings):
        """Add the fake directory's group, as the "Add from AD" page does."""
        groups, result = sync.add_groups(FakeDirectory.groups_list, **settings)
        self.assertFalse(result.errors)
        return groups[0]

    def _sync(self):
        result = sync.sync_all()
        self.assertFalse(result.errors)
        return result

    def test_sync_and_review(self):
        group = self._add(reviewer=self.reviewer)
        self.assertTrue(group.review_enabled)
        self.assertIsNotNone(group.members_synced)

        alice = GroupMembership.objects.get(account__sam_account_name='alice')
        self.assertEqual(alice.member_since, ADDED)
        self.assertEqual(alice.member_since_source, MemberSinceSourceChoices.DIRECTORY)
        bob = GroupMembership.objects.get(account__sam_account_name='bob')
        self.assertEqual(bob.member_since_source, MemberSinceSourceChoices.FIRST_SEEN)

        campaign, _ = campaigns.start_campaign(group, user=self.admin, sync=False)
        self.assertEqual(campaign.items.count(), 3)
        with self.assertRaises(ValidationError):
            campaigns.start_campaign(group, sync=False)

        items = {item.sam_account_name: item for item in campaign.items.all()}
        # A removal needs a reason.
        with self.assertRaises(ValidationError):
            campaigns.decide(items['bob'], self.admin, DecisionChoices.REMOVE)
        # Nobody reviews their own account.
        with self.assertRaises(ValidationError):
            campaigns.decide(items['carol'], self.admin.__class__(username='carol', is_superuser=True),
                             DecisionChoices.APPROVE)
        campaigns.decide(items['alice'], self.admin, DecisionChoices.APPROVE)
        campaigns.decide(items['bob'], self.admin, DecisionChoices.REMOVE, 'Left the team')
        with self.assertRaises(ValidationError):
            campaigns.complete_campaign(campaign, self.admin)
        campaigns.decide(items['carol'], self.admin, DecisionChoices.APPROVE)
        campaigns.complete_campaign(campaign, self.admin, 'Ticket 1')
        campaign.refresh_from_db()
        self.assertEqual(campaign.status, CampaignStatusChoices.COMPLETED)
        with self.assertRaises(ValidationError):
            campaigns.decide(items['alice'], self.admin, DecisionChoices.REMOVE, 'too late')

        # Bob is removed in AD: the next sync records it.
        FakeDirectory.members.accounts = [account('alice'), account('carol')]
        self._sync()
        bob.refresh_from_db()
        self.assertIsNotNone(bob.removed_at)
        items['bob'].refresh_from_db()
        self.assertEqual(items['bob'].removed_from_group, bob.removed_at)
        self.assertGreater(group.next_review_due, campaign.completed_at.date())

    def test_reviewer_rights(self):
        group = self._add(reviewer=self.admin)
        campaign, _ = campaigns.start_campaign(group, sync=False)
        other = User.objects.create_user('dave', password='x')
        self.assertFalse(campaigns.can_review(other, campaign))

    def test_sync_is_a_system_write(self):
        """A sync started from a web request is not logged under (or gated as) the user's change."""
        request = RequestFactory().get('/')
        request.user = self.admin
        request.id = uuid.uuid4()
        token = current_request.set(request)
        try:
            self._add()
            self._sync()
        finally:
            current_request.reset(token)
        self.assertTrue(ADGroup.objects.exists())
        self.assertFalse(ObjectChange.objects.filter(changed_object_type__app_label='netbox_group_review').exists())

    def test_sync_skips_approval_gating(self):
        """Sync writes set netbox-change-approval's applying_change flag, so it lets them through."""
        import contextvars
        import sys
        import types
        from contextlib import contextmanager

        flag = contextvars.ContextVar('applying_change', default=False)
        seen = []

        @contextmanager
        def applying_change_on():
            token = flag.set(True)
            try:
                yield
            finally:
                flag.reset(token)

        fake = types.ModuleType('netbox_change_approval.context')
        fake.applying_change_on = applying_change_on
        modules = {'netbox_change_approval': types.ModuleType('netbox_change_approval'),
                   'netbox_change_approval.context': fake}
        original_save = ADGroup.save

        def save(obj, *args, **kwargs):
            seen.append(flag.get())
            return original_save(obj, *args, **kwargs)

        with mock.patch.dict(sys.modules, modules), mock.patch.object(ADGroup, 'save', save):
            self._add()
            self._sync()
        self.assertTrue(seen)
        self.assertTrue(all(seen))

    def test_sync_follows_renames_and_deletes(self):
        group = self._add()
        FakeDirectory.groups_list[0].name = 'Firewall Operators'
        FakeDirectory.groups_list[0].distinguished_name = 'CN=Firewall Operators,OU=Moved,DC=example,DC=org'
        self._sync()
        group.refresh_from_db()
        self.assertEqual(group.name, 'Firewall Operators')
        FakeDirectory.groups_list = []
        self._sync()
        group.refresh_from_db()
        self.assertFalse(group.in_directory)

    def test_add_from_ad_page(self):
        self.client.force_login(self.admin)
        url = reverse('plugins:netbox_group_review:adgroup_add_from_ad')
        guid = FakeDirectory.groups_list[0].object_guid
        with mock.patch('netbox_group_review.views.Directory', FakeDirectory), \
                mock.patch('netbox_group_review.views.config_problems', return_value=[]):
            response = self.client.get(url, {'q': 'firewall'})
            self.assertContains(response, str(guid))
            response = self.client.post(url + '?q=firewall', {'guid': str(guid), 'review_interval_days': 180})
        group = ADGroup.objects.get()
        self.assertRedirects(response, group.get_absolute_url(), fetch_redirect_response=False)
        self.assertEqual(group.review_interval_days, 180)
        self.assertEqual(group.memberships.count(), 3)
        # Never reviewed, so its first review starts at once.
        self.assertEqual(group.open_review.items.count(), 3)

    @override_settings(PLUGINS_CONFIG={'netbox_group_review': {'server_uri': ''}})
    def test_missing_settings_are_named(self):
        """Without a connection the buttons still show, and the list says what is missing."""
        self.client.force_login(self.admin)
        response = self.client.get(reverse('plugins:netbox_group_review:adgroup_list'))
        self.assertContains(response, 'Add from AD')
        self.assertContains(response, 'server_uri is not set.')

    @override_settings(PLUGINS_CONFIG={'netbox_group_review': {'tls_verify': False}})
    def test_unverified_tls_is_warned_about(self):
        self.client.force_login(self.admin)
        response = self.client.get(reverse('plugins:netbox_group_review:adgroup_list'))
        self.assertContains(response, 'tls_verify is off')

    def test_sync_needs_sync_permission(self):
        self.client.force_login(self.reviewer)
        with mock.patch('netbox_group_review.views.config_problems', return_value=[]):
            response = self.client.post(reverse('plugins:netbox_group_review:sync_now'))
        self.assertEqual(response.status_code, 403)

    @override_settings(EXEMPT_VIEW_PERMISSIONS=['*'], LOGIN_REQUIRED=False)
    def test_pages(self):
        group = self._add()
        campaign, _ = campaigns.start_campaign(group, user=self.admin, sync=False)
        self.client.force_login(self.admin)
        membership = GroupMembership.objects.first()

        urls = [
            reverse('plugins:netbox_group_review:adgroup_list'),
            group.get_absolute_url(),
            reverse('plugins:netbox_group_review:adgroup_edit', args=[group.pk]),
            reverse('plugins:netbox_group_review:adgroup_start_review') + f'?pk={group.pk}',
            reverse('plugins:netbox_group_review:adaccount_list'),
            membership.account.get_absolute_url(),
            reverse('plugins:netbox_group_review:groupmembership_list'),
            membership.get_absolute_url(),
            reverse('plugins:netbox_group_review:reviewcampaign_list'),
            campaign.get_absolute_url(),
            campaign.get_absolute_url() + '?decision=pending',
            reverse('plugins:netbox_group_review:reviewcampaign_complete', args=[campaign.pk]),
            reverse('plugins:netbox_group_review:reviewcampaign_report', args=[campaign.pk]),
            reverse('plugins:netbox_group_review:reviewcampaign_report', args=[campaign.pk]) + '?format=csv',
            reverse('plugins:netbox_group_review:reviewcampaign_report', args=[campaign.pk]) + '?format=xlsx',
            reverse('plugins:netbox_group_review:adgroup_members_report', args=[group.pk]) + '?format=csv',
            reverse('plugins:netbox_group_review:adgroup_members_report', args=[group.pk]) + '?format=xlsx',
            '/api/plugins/group-review/groups/',
            '/api/plugins/group-review/reviews/',
        ]
        for url in urls:
            with self.subTest(url=url):
                self.assertEqual(self.client.get(url).status_code, 200)

        # Without openpyxl there is no Excel download.
        with mock.patch('netbox_group_review.reports.excel_available', return_value=False):
            url = reverse('plugins:netbox_group_review:reviewcampaign_report', args=[campaign.pk])
            self.assertEqual(self.client.get(url + '?format=xlsx').status_code, 404)
            self.assertNotContains(self.client.get(campaign.get_absolute_url()), 'format=xlsx')

        # Decisions through the review page.
        item = campaign.items.get(sam_account_name='alice')
        response = self.client.post(
            reverse('plugins:netbox_group_review:reviewcampaign_decide', args=[campaign.pk]),
            {f'decision_{item.pk}': 'approve', f'comment_{item.pk}': ''},
        )
        self.assertEqual(response.status_code, 302)
        item.refresh_from_db()
        self.assertEqual(item.decision, DecisionChoices.APPROVE)
        self.assertEqual(item.decided_by_name, 'admin')
        self.assertEqual(ReviewCampaign.objects.get().counts()['approve'], 1)
