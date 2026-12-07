"""
REST API: /api/plugins/group-review/.

Read-only, except the review settings of a group (PATCH /groups/<id>/).
Reviews and decisions are made in the web interface, where the reviewer
sees each member's data.
"""
from netbox.api.viewsets import NetBoxModelViewSet, NetBoxReadOnlyModelViewSet

from .. import filtersets
from ..models import ADAccount, ADGroup, GroupMembership, ReviewCampaign
from . import serializers


class ADGroupViewSet(NetBoxModelViewSet):
    queryset = ADGroup.objects.select_related('reviewer', 'reviewer_group').prefetch_related('tags')
    serializer_class = serializers.ADGroupSerializer
    filterset_class = filtersets.ADGroupFilterSet
    # Groups come from AD: no POST.
    http_method_names = ['get', 'patch', 'put', 'head', 'options']


class ADAccountViewSet(NetBoxReadOnlyModelViewSet):
    queryset = ADAccount.objects.prefetch_related('tags')
    serializer_class = serializers.ADAccountSerializer
    filterset_class = filtersets.ADAccountFilterSet


class GroupMembershipViewSet(NetBoxReadOnlyModelViewSet):
    queryset = GroupMembership.objects.select_related('group', 'account')
    serializer_class = serializers.GroupMembershipSerializer
    filterset_class = filtersets.GroupMembershipFilterSet


class ReviewCampaignViewSet(NetBoxReadOnlyModelViewSet):
    queryset = ReviewCampaign.objects.select_related('group', 'reviewer', 'reviewer_group').prefetch_related(
        'items', 'tags',
    )
    serializer_class = serializers.ReviewCampaignSerializer
    filterset_class = filtersets.ReviewCampaignFilterSet
