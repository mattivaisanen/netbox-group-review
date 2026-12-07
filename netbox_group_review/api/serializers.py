from netbox.api.fields import ChoiceField
from netbox.api.serializers import NetBoxModelSerializer
from rest_framework import serializers
from users.api.serializers import GroupSerializer, UserSerializer

from ..choices import AccountTypeChoices, CampaignStatusChoices, DecisionChoices, MemberSinceSourceChoices
from ..models import ADAccount, ADGroup, GroupMembership, ReviewCampaign, ReviewItem


class ADGroupSerializer(NetBoxModelSerializer):
    reviewer = UserSerializer(nested=True, required=False, allow_null=True)
    reviewer_group = GroupSerializer(nested=True, required=False, allow_null=True)
    next_review_due = serializers.DateField(read_only=True)

    class Meta:
        model = ADGroup
        fields = (
            'id', 'url', 'display_url', 'display', 'name', 'distinguished_name', 'object_guid', 'description',
            'when_created', 'in_directory', 'last_synced', 'members_synced', 'review_enabled',
            'review_interval_days', 'reviewer', 'reviewer_group', 'next_review_due', 'comments', 'tags',
            'custom_fields', 'created', 'last_updated',
        )
        # Only the review settings can be changed; the rest comes from AD.
        read_only_fields = (
            'name', 'distinguished_name', 'object_guid', 'description', 'when_created', 'in_directory',
            'last_synced', 'members_synced',
        )
        brief_fields = ('id', 'url', 'display', 'name', 'description')


class ADAccountSerializer(NetBoxModelSerializer):
    account_type = ChoiceField(choices=AccountTypeChoices, read_only=True)

    class Meta:
        model = ADAccount
        fields = (
            'id', 'url', 'display_url', 'display', 'sam_account_name', 'display_name', 'user_principal_name',
            'email', 'description', 'account_type', 'enabled', 'distinguished_name', 'object_guid', 'when_created',
            'last_logon', 'password_last_set', 'account_expires', 'last_synced', 'tags', 'custom_fields',
            'created', 'last_updated',
        )
        brief_fields = ('id', 'url', 'display', 'sam_account_name', 'display_name')


class GroupMembershipSerializer(NetBoxModelSerializer):
    group = ADGroupSerializer(nested=True, read_only=True)
    account = ADAccountSerializer(nested=True, read_only=True)
    member_since_source = ChoiceField(choices=MemberSinceSourceChoices, read_only=True)

    class Meta:
        model = GroupMembership
        fields = (
            'id', 'url', 'display_url', 'display', 'group', 'account', 'member_since', 'member_since_source',
            'first_seen', 'last_seen', 'removed_at', 'created', 'last_updated',
        )
        brief_fields = ('id', 'url', 'display')


class ReviewItemSerializer(serializers.ModelSerializer):
    account_type = ChoiceField(choices=AccountTypeChoices, read_only=True)
    member_since_source = ChoiceField(choices=MemberSinceSourceChoices, read_only=True)
    decision = ChoiceField(choices=DecisionChoices, read_only=True)

    class Meta:
        model = ReviewItem
        fields = (
            'id', 'campaign', 'account', 'sam_account_name', 'display_name', 'distinguished_name', 'account_type',
            'enabled', 'when_created', 'last_logon', 'member_since', 'member_since_source', 'decision', 'comment',
            'decided_by_name', 'decided_at',
        )
        read_only_fields = fields


class ReviewCampaignSerializer(NetBoxModelSerializer):
    group = ADGroupSerializer(nested=True, read_only=True)
    status = ChoiceField(choices=CampaignStatusChoices, read_only=True)
    reviewer = UserSerializer(nested=True, read_only=True)
    reviewer_group = GroupSerializer(nested=True, read_only=True)
    items = ReviewItemSerializer(many=True, read_only=True)

    class Meta:
        model = ReviewCampaign
        fields = (
            'id', 'url', 'display_url', 'display', 'name', 'group', 'status', 'reviewer', 'reviewer_group',
            'due_date', 'data_as_of', 'started_by', 'completed_at', 'completed_by', 'comments', 'items', 'tags',
            'custom_fields', 'created', 'last_updated',
        )
        brief_fields = ('id', 'url', 'display', 'name', 'status')
