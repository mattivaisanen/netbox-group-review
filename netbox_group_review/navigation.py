from django.utils.translation import gettext_lazy as _
from netbox.plugins import PluginMenu, PluginMenuItem

# Its own tab in the navigation bar.
menu = PluginMenu(
    label=_('AD Review'),
    icon_class='mdi mdi-account-check-outline',
    groups=(
        (_('Reviews'), (
            PluginMenuItem(
                link='plugins:netbox_group_review:reviewcampaign_list',
                link_text=_('Reviews'),
                permissions=['netbox_group_review.view_reviewcampaign'],
            ),
        )),
        (_('Active Directory'), (
            PluginMenuItem(
                link='plugins:netbox_group_review:adgroup_list',
                link_text=_('Groups'),
                permissions=['netbox_group_review.view_adgroup'],
            ),
            PluginMenuItem(
                link='plugins:netbox_group_review:adaccount_list',
                link_text=_('Accounts'),
                permissions=['netbox_group_review.view_adaccount'],
            ),
            PluginMenuItem(
                link='plugins:netbox_group_review:groupmembership_list',
                link_text=_('Memberships'),
                permissions=['netbox_group_review.view_groupmembership'],
            ),
        )),
    ),
)
