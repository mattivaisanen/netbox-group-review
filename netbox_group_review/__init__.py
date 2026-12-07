"""
NetBox plugin for periodic access reviews of Active Directory group
membership. See README.md and docs/.
"""
from netbox.plugins import PluginConfig


class GroupReviewConfig(PluginConfig):
    name = 'netbox_group_review'
    verbose_name = 'AD Group Review'
    description = 'Periodic access reviews of Active Directory group membership, with audit reports.'
    version = '0.1.0'
    author = 'Matti'
    base_url = 'group-review'
    # The oldest NetBox release the tests run on.
    min_version = '4.7.0'

    # Set in configuration.py (PLUGINS_CONFIG['netbox_group_review']).
    # See docs/configuration.md.
    default_settings = {
        # Connection. server_uri accepts ldap:// or ldaps://, one URI or a
        # list (tried in order, for failover between domain controllers).
        'server_uri': '',
        'bind_dn': '',
        'bind_password': '',
        'start_tls': False,
        # CA certificate file used to verify the server. Empty: system store.
        'ca_cert_file': '',
        # False turns off the check of the server certificate (trust and
        # host name). The traffic is still encrypted, but anyone who can
        # impersonate a domain controller can read the bind password.
        'tls_verify': True,
        'timeout': 10,
        # Where groups are searched for: one DN or a list, usually the
        # domain root. Groups are found by name, so OUs need not be listed.
        'base_dn': '',
        # Only objects matching this filter can be added as groups.
        'group_filter': '(objectClass=group)',
        # Where member accounts are searched for (one DN or a list).
        # Empty: base_dn.
        'user_base_dn': '',
        # Most groups shown for one search on the "Add from AD" page.
        'search_limit': 50,
        # Minutes between automatic syncs of the added groups. 0 turns the
        # background sync off.
        'sync_interval': 1440,
        # Start a review automatically when a group's next review is due.
        'auto_start_reviews': True,
        # Days a reviewer gets to finish a review.
        'review_days': 30,
        # Refuse a decision on an account whose sAMAccountName matches the
        # reviewer's NetBox username (no reviewing your own access).
        'block_self_review': True,
        # Highlight accounts with no logon in this many days on the review page.
        'stale_logon_days': 90,
    }

    menu = 'navigation.menu'

    def ready(self):
        super().ready()
        from . import jobs  # noqa: F401 (registers the background sync job)


config = GroupReviewConfig
