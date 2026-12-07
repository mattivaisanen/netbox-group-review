"""Extra buttons for NetBox object lists."""
from django.utils.translation import gettext_lazy as _
from netbox.object_actions import ObjectAction


class StartReview(ObjectAction):
    """'Start Review' for the ticked groups in the group list."""
    name = 'start_review'
    label = _('Start Review')
    multi = True
    permissions_required = {'view'}
    template_name = 'netbox_group_review/buttons/start_review.html'
