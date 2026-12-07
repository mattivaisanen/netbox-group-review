"""
Sync and the review workflow, against a fake directory. Also opens every
page once, so template errors show up here.
"""
import uuid
from datetime import datetime, timezone
from unittest import mock

from django.core.exceptions import ValidationError
from django.test import TestCase, override_settings
from django.urls import reverse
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

    def groups(self):
        return iter(self.groups_list)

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

    def _sync(self):
        result = sync.sync_all()
        self.assertFalse(result.errors)
        return result

    def test_sync_and_review(self):
        self._sync()
        group = ADGroup.objects.get()
        # Members are read only for groups under review.
        self.assertIsNone(group.members_synced)
        group.review_enabled = True
        group.reviewer = self.reviewer
        group.save()
        self._sync()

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
        self._sync()
        group = ADGroup.objects.get()
        group.review_enabled = True
        group.reviewer = self.admin
        group.save()
        self._sync()
        campaign, _ = campaigns.start_campaign(group, sync=False)
        other = User.objects.create_user('dave', password='x')
        self.assertFalse(campaigns.can_review(other, campaign))

    @override_settings(EXEMPT_VIEW_PERMISSIONS=['*'], LOGIN_REQUIRED=False)
    def test_pages(self):
        self._sync()
        group = ADGroup.objects.get()
        group.review_enabled = True
        group.save()
        self._sync()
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
