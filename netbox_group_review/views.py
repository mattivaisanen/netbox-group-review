import uuid

from django.contrib import messages
from django.core.exceptions import PermissionDenied, ValidationError
from django.db.models import Count, Q
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils.http import url_has_allowed_host_and_scheme
from django.utils.translation import gettext as _
from django.utils.translation import ngettext
from django.views.generic import View
from netbox.object_actions import BulkDelete, BulkEdit, BulkExport, DeleteObject, EditObject
from netbox.plugins.utils import get_plugin_config
from netbox.views import generic
from utilities.views import ConditionalLoginRequiredMixin, register_model_view

from . import filtersets, forms, reports, tables
from .campaigns import can_review, complete_campaign, decide, is_self_review, start_campaign, start_due_reviews
from .choices import CampaignStatusChoices, DecisionChoices
from .filtersets import ReviewItemFilterSet
from .jobs import SyncJob
from .ldap_client import Directory, DirectoryError, config_problems, tls_unverified
from .models import ADAccount, ADGroup, GroupMembership, ReviewCampaign
from .object_actions import StartReview
from .sync import add_groups


def _safe_return_url(request, default):
    url = request.POST.get('return_url') or request.GET.get('return_url')
    if url and url_has_allowed_host_and_scheme(url, allowed_hosts={request.get_host()}):
        return url
    return default


def _with_counts(campaigns):
    """Add the number of members and of pending decisions to each review."""
    return campaigns.annotate(
        item_count=Count('items'),
        pending_count=Count('items', filter=Q(items__decision=DecisionChoices.PENDING)),
    )


def _require(request, *perms):
    if not request.user.has_perms(perms):
        raise PermissionDenied


#
# Groups
#

@register_model_view(ADGroup, 'list', path='', detail=False)
class ADGroupListView(generic.ObjectListView):
    queryset = ADGroup.objects.select_related('reviewer', 'reviewer_group').annotate(
        members=Count('memberships', filter=Q(memberships__removed_at__isnull=True)),
    )
    filterset = filtersets.ADGroupFilterSet
    filterset_form = forms.ADGroupFilterForm
    table = tables.ADGroupTable
    # Groups come from AD, so there is no Add or Import.
    actions = (BulkExport, BulkEdit, StartReview, BulkDelete)
    template_name = 'netbox_group_review/adgroup_list.html'

    def get_extra_context(self, request):
        return {'config_problems': config_problems(), 'tls_unverified': tls_unverified()}


@register_model_view(ADGroup)
class ADGroupView(generic.ObjectView):
    queryset = ADGroup.objects.select_related('reviewer', 'reviewer_group')
    actions = (EditObject, DeleteObject)

    def get_extra_context(self, request, instance):
        memberships = instance.memberships.filter(removed_at__isnull=True).select_related('account')
        member_table = tables.GroupMembershipTable(memberships, exclude=('group',))
        member_table.configure(request)
        campaign_table = tables.ReviewCampaignTable(
            _with_counts(instance.campaigns.all()), exclude=('group',),
        )
        return {
            'member_count': memberships.count(),
            'member_table': member_table,
            'campaign_table': campaign_table,
            'open_review': instance.open_review,
            'excel': reports.excel_available(),
        }


@register_model_view(ADGroup, 'edit')
class ADGroupEditView(generic.ObjectEditView):
    queryset = ADGroup.objects.all()
    form = forms.ADGroupForm


@register_model_view(ADGroup, 'delete')
class ADGroupDeleteView(generic.ObjectDeleteView):
    queryset = ADGroup.objects.all()


@register_model_view(ADGroup, 'bulk_edit', path='edit', detail=False)
class ADGroupBulkEditView(generic.BulkEditView):
    queryset = ADGroup.objects.all()
    filterset = filtersets.ADGroupFilterSet
    table = tables.ADGroupTable
    form = forms.ADGroupBulkEditForm


@register_model_view(ADGroup, 'bulk_delete', path='delete', detail=False)
class ADGroupBulkDeleteView(generic.BulkDeleteView):
    queryset = ADGroup.objects.all()
    filterset = filtersets.ADGroupFilterSet
    table = tables.ADGroupTable


@register_model_view(ADGroup, 'members_report', path='report')
class ADGroupMembersReportView(ConditionalLoginRequiredMixin, View):
    """Current members of a group as CSV or Excel (?format=csv|xlsx)."""

    def get(self, request, pk):
        _require(request, 'netbox_group_review.view_adgroup', 'netbox_group_review.view_groupmembership')
        group = get_object_or_404(ADGroup.objects.restrict(request.user, 'view'), pk=pk)
        if request.GET.get('format') == 'xlsx' and reports.excel_available():
            name = reports.filename(group.name, 'members', extension='xlsx')
            return reports.xlsx_response(name, reports.MEMBERS_HEADER, reports.member_rows(group))
        name = reports.filename(group.name, 'members', extension='csv')
        return reports.csv_response(name, reports.MEMBERS_HEADER, reports.member_rows(group))


@register_model_view(ADGroup, 'start_review', path='start-review', detail=False)
class StartReviewView(ConditionalLoginRequiredMixin, View):
    """
    Start a review of the selected groups (from the group list), or of one
    group (?pk=<id> from its page).
    """
    template_name = 'netbox_group_review/start_review.html'

    def _groups(self, request, source):
        pks = [pk for pk in source.getlist('pk') if str(pk).isdigit()]
        return ADGroup.objects.restrict(request.user, 'view').filter(pk__in=pks)

    def get(self, request):
        _require(request, 'netbox_group_review.add_reviewcampaign')
        return self._render(request, self._groups(request, request.GET), forms.StartReviewForm())

    def post(self, request):
        _require(request, 'netbox_group_review.add_reviewcampaign')
        groups = self._groups(request, request.POST)
        default_return = _safe_return_url(request, reverse('plugins:netbox_group_review:adgroup_list'))
        if '_apply' not in request.POST:
            # Arrived from the group list's bulk button: show the form.
            return self._render(request, groups, forms.StartReviewForm())

        form = forms.StartReviewForm(request.POST)
        if not form.is_valid():
            return self._render(request, groups, form)
        started = []
        for group in groups:
            try:
                campaign, warning = start_campaign(
                    group, due_date=form.cleaned_data['due_date'],
                    name=form.cleaned_data['name'] or None,
                )
            except ValidationError as error:
                messages.error(request, '; '.join(error.messages))
                continue
            started.append(campaign)
            if warning:
                messages.warning(request, _('{group}: could not read AD, used data synced {when}. ({error})').format(
                    group=group, when=group.members_synced, error=warning,
                ))
        if started:
            messages.success(request, ngettext(
                'Started {count} review.', 'Started {count} reviews.', len(started),
            ).format(count=len(started)))
        if len(started) == 1:
            return redirect(started[0].get_absolute_url())
        return redirect(default_return)

    def _render(self, request, groups, form):
        return render(request, self.template_name, {
            'groups': groups,
            'form': form,
            'return_url': _safe_return_url(request, ''),
        })


@register_model_view(ADGroup, 'add_from_ad', path='add-from-ad', detail=False)
class AddFromADView(ConditionalLoginRequiredMixin, View):
    """
    Find groups in AD by name and add the ticked ones. Only added groups are
    kept in NetBox and synced, however many groups AD holds.
    """
    template_name = 'netbox_group_review/add_from_ad.html'

    def get(self, request):
        _require(request, 'netbox_group_review.add_adgroup')
        if problems := config_problems():
            messages.error(request, _('The AD connection is not set up: {problems}').format(
                problems=' '.join(problems),
            ))
            return redirect('plugins:netbox_group_review:adgroup_list')
        search_form = forms.FindGroupsForm(request.GET or None)
        results, more = [], False
        if search_form.is_valid():
            try:
                with Directory() as directory:
                    results, more = directory.find_groups(search_form.cleaned_data['q'])
            except DirectoryError as error:
                messages.error(request, str(error))
            added = set(ADGroup.objects.filter(
                object_guid__in=[entry.object_guid for entry in results],
            ).values_list('object_guid', flat=True))
            for entry in results:
                entry.added = entry.object_guid in added
        return render(request, self.template_name, {
            'search_form': search_form,
            'add_form': forms.AddGroupsForm(),
            'results': results,
            'more': more,
        })

    def post(self, request):
        _require(request, 'netbox_group_review.add_adgroup')
        form = forms.AddGroupsForm(request.POST)
        if not form.is_valid():
            messages.error(request, _('Check the review settings.'))
            return redirect(request.get_full_path())
        guids = []
        for value in request.POST.getlist('guid'):
            try:
                guids.append(uuid.UUID(value))
            except ValueError:
                continue
        try:
            # Read each group again from AD: only what AD says is stored.
            with Directory() as directory:
                entries = [entry for entry in map(directory.group_by_guid, guids) if entry is not None]
            groups, result = add_groups(entries, **form.cleaned_data)
        except DirectoryError as error:
            messages.error(request, str(error))
            return redirect(request.get_full_path())
        for error in result.errors:
            messages.error(request, error)
        messages.success(request, ngettext(
            'Added {count} group.', 'Added {count} groups.', len(groups),
        ).format(count=len(groups)))
        # A new group has never been reviewed, so its first review is due now.
        started = start_due_reviews(groups)
        if started:
            messages.info(request, ngettext(
                'Started {count} review.', 'Started {count} reviews.', len(started),
            ).format(count=len(started)))
        if len(groups) == 1:
            return redirect(groups[0].get_absolute_url())
        return redirect('plugins:netbox_group_review:adgroup_list')


class SyncNowView(ConditionalLoginRequiredMixin, View):
    """Run the AD sync now in the background worker. Needs the "sync" action on AD groups."""

    def post(self, request):
        _require(request, 'netbox_group_review.sync_adgroup')
        if problems := config_problems():
            messages.error(request, _('The AD connection is not set up: {problems}').format(
                problems=' '.join(problems),
            ))
            return redirect('plugins:netbox_group_review:adgroup_list')
        job = SyncJob.enqueue(user=request.user)
        messages.info(request, _('Sync of the added groups started. The job page shows its progress.'))
        return redirect(job.get_absolute_url())


#
# Accounts and memberships (mirrors of AD, read-only here)
#

@register_model_view(ADAccount, 'list', path='', detail=False)
class ADAccountListView(generic.ObjectListView):
    queryset = ADAccount.objects.all()
    filterset = filtersets.ADAccountFilterSet
    filterset_form = forms.ADAccountFilterForm
    table = tables.ADAccountTable
    actions = (BulkExport,)


@register_model_view(ADAccount)
class ADAccountView(generic.ObjectView):
    queryset = ADAccount.objects.all()
    actions = ()

    def get_extra_context(self, request, instance):
        table = tables.GroupMembershipTable(
            instance.memberships.select_related('group'), exclude=('account', 'display_name'),
        )
        table.configure(request)
        items = instance.review_items.select_related('campaign', 'campaign__group').order_by('-campaign__created')
        return {'membership_table': table, 'review_items': items}


@register_model_view(GroupMembership, 'list', path='', detail=False)
class GroupMembershipListView(generic.ObjectListView):
    queryset = GroupMembership.objects.select_related('group', 'account')
    filterset = filtersets.GroupMembershipFilterSet
    filterset_form = forms.GroupMembershipFilterForm
    table = tables.GroupMembershipTable
    actions = (BulkExport,)


@register_model_view(GroupMembership)
class GroupMembershipView(generic.ObjectView):
    queryset = GroupMembership.objects.select_related('group', 'account')
    actions = ()


#
# Reviews
#

@register_model_view(ReviewCampaign, 'list', path='', detail=False)
class ReviewCampaignListView(generic.ObjectListView):
    queryset = _with_counts(ReviewCampaign.objects.select_related('group', 'reviewer', 'reviewer_group'))
    filterset = filtersets.ReviewCampaignFilterSet
    filterset_form = forms.ReviewCampaignFilterForm
    table = tables.ReviewCampaignTable
    # Reviews are started from groups.
    actions = (BulkExport,)


@register_model_view(ReviewCampaign)
class ReviewCampaignView(generic.ObjectView):
    """The review page: every member with its data and a decision."""
    queryset = ReviewCampaign.objects.select_related('group', 'reviewer', 'reviewer_group')
    actions = (EditObject, DeleteObject)

    def get_extra_context(self, request, instance):
        items = ReviewItemFilterSet(request.GET, instance.items.select_related('membership', 'campaign')).qs
        items = list(items)
        for item in items:
            item.self_review = is_self_review(request.user, item)
        return {
            'items': items,
            'counts': instance.counts(),
            'can_review': instance.is_open and can_review(request.user, instance),
            'decision_filter': request.GET.get('decision', ''),
            'excel': reports.excel_available(),
            'stale_logon_days': get_plugin_config('netbox_group_review', 'stale_logon_days'),
            'decision_filters': (
                ('', _('All')), (DecisionChoices.PENDING, _('Pending')),
                (DecisionChoices.APPROVE, _('Approved')), (DecisionChoices.REMOVE, _('Remove')),
            ),
        }


@register_model_view(ReviewCampaign, 'edit')
class ReviewCampaignEditView(generic.ObjectEditView):
    queryset = ReviewCampaign.objects.filter(status=CampaignStatusChoices.OPEN)
    form = forms.ReviewCampaignForm


@register_model_view(ReviewCampaign, 'delete')
class ReviewCampaignDeleteView(generic.ObjectDeleteView):
    """Reviews are audit evidence: only superusers may delete one."""
    queryset = ReviewCampaign.objects.all()

    def dispatch(self, request, *args, **kwargs):
        if not request.user.is_superuser:
            raise PermissionDenied
        return super().dispatch(request, *args, **kwargs)


@register_model_view(ReviewCampaign, 'decide', path='decide')
class DecideView(ConditionalLoginRequiredMixin, View):
    """
    Save the decisions from the review page. Each row posts
    decision_<item id> and comment_<item id>; rows left at "--" are skipped.
    """

    def post(self, request, pk):
        campaign = get_object_or_404(ReviewCampaign.objects.restrict(request.user, 'view'), pk=pk)
        if not campaign.is_open or not can_review(request.user, campaign):
            raise PermissionDenied
        saved, errors = 0, []
        for item in campaign.items.all():
            decision = request.POST.get(f'decision_{item.pk}', '')
            if not decision:
                continue
            comment = request.POST.get(f'comment_{item.pk}', '')
            if decision == item.decision and comment.strip() == item.comment:
                continue
            try:
                decide(item, request.user, decision, comment)
                saved += 1
            except (ValidationError, PermissionDenied) as error:
                errors.append(' '.join(getattr(error, 'messages', [str(error)])))
        for error in errors:
            messages.error(request, error)
        if saved:
            messages.success(request, ngettext(
                'Saved {count} decision.', 'Saved {count} decisions.', saved,
            ).format(count=saved))
        return redirect(_safe_return_url(request, campaign.get_absolute_url()))


@register_model_view(ReviewCampaign, 'complete', path='complete')
class CompleteReviewView(ConditionalLoginRequiredMixin, View):
    """Close a review. Every member must have a decision."""
    template_name = 'netbox_group_review/complete_review.html'

    def _campaign(self, request, pk):
        campaign = get_object_or_404(ReviewCampaign.objects.restrict(request.user, 'view'), pk=pk)
        if not campaign.is_open or not can_review(request.user, campaign):
            raise PermissionDenied
        return campaign

    def get(self, request, pk):
        campaign = self._campaign(request, pk)
        return render(request, self.template_name, {
            'object': campaign, 'form': forms.CompleteReviewForm(), 'counts': campaign.counts(),
        })

    def post(self, request, pk):
        campaign = self._campaign(request, pk)
        form = forms.CompleteReviewForm(request.POST)
        if form.is_valid():
            try:
                complete_campaign(campaign, request.user, form.cleaned_data['comments'])
                messages.success(request, _('Review completed.'))
                return redirect(campaign.get_absolute_url())
            except ValidationError as error:
                messages.error(request, '; '.join(error.messages))
        return render(request, self.template_name, {
            'object': campaign, 'form': form, 'counts': campaign.counts(),
        })


@register_model_view(ReviewCampaign, 'cancel', path='cancel')
class CancelReviewView(ConditionalLoginRequiredMixin, View):
    """Cancel an open review (e.g. started by mistake). It is kept, marked Cancelled."""

    def post(self, request, pk):
        _require(request, 'netbox_group_review.change_reviewcampaign')
        campaign = get_object_or_404(ReviewCampaign.objects.restrict(request.user, 'change'), pk=pk)
        if campaign.is_open:
            campaign.status = CampaignStatusChoices.CANCELLED
            campaign.comments = '\n\n'.join(filter(None, (
                campaign.comments, _('Cancelled by {user}.').format(user=request.user.username),
            )))
            campaign.save()
            messages.success(request, _('Review cancelled.'))
        return redirect(campaign.get_absolute_url())


@register_model_view(ReviewCampaign, 'report', path='report')
class ReviewReportView(ConditionalLoginRequiredMixin, View):
    """The review as CSV, Excel or a printable page (?format=csv|xlsx|print)."""

    def get(self, request, pk):
        campaign = get_object_or_404(
            ReviewCampaign.objects.restrict(request.user, 'view').select_related('group'), pk=pk,
        )
        export = request.GET.get('format', 'print')
        if export == 'csv':
            name = reports.filename(campaign.group.name, campaign.name, extension='csv')
            return reports.csv_response(name, reports.CAMPAIGN_HEADER, reports.campaign_rows(campaign))
        if export == 'xlsx' and reports.excel_available():
            name = reports.filename(campaign.group.name, campaign.name, extension='xlsx')
            return reports.xlsx_response(
                name, reports.CAMPAIGN_HEADER, reports.campaign_rows(campaign),
                summary=reports.campaign_summary(campaign),
            )
        if export != 'print':
            raise Http404
        return render(request, 'netbox_group_review/review_report.html', {
            'object': campaign,
            'summary': [(label, reports.as_text(value)) for label, value in reports.campaign_summary(campaign)],
            # The DN column is left out to fit the page.
            'header': reports.CAMPAIGN_HEADER[:-1],
            'rows': [[reports.as_text(value) for value in row[:-1]] for row in reports.campaign_rows(campaign)],
        })
