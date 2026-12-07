# netbox-group-review

A NetBox plugin for yearly access reviews of Active Directory groups.

Access rights pile up: people change roles, leave projects or leave the
company, and their AD group memberships often stay. Standards such as
ISO/IEC 27001 (control 5.18, access rights) expect these rights to be
reviewed at planned intervals, and the review to be recorded. This plugin
does that review inside NetBox:

1. It reads groups from Active Directory over LDAP (read-only).
2. You pick the groups that need reviewing and who reviews each one.
3. Once a year (or at the interval you set) a review starts for each
   group. The reviewer goes through the members one by one and marks
   each as **Approve** or **Remove**, with a comment.
4. Every decision is stored with who made it and when. The finished
   review can be downloaded as Excel, CSV or a printable page (PDF), and
   handed to an auditor as evidence.

For each member the reviewer sees:

- account type, enabled or disabled
- when the account was created, and its age
- last logon date, and how long ago that was
- how long the account has been in the group

The plugin never changes AD. Members marked for removal are removed by an
administrator in AD as usual; the next sync records the removal date in
the review, which closes the loop for the auditor.

## Requirements

- NetBox 4.7 or later
- An AD account that can read the groups and users (a normal domain user
  is enough)

## Installation

```bash
source /opt/netbox/venv/bin/activate
pip install git+https://github.com/mattivaisanen/netbox-group-review.git
```

Add the plugin to `configuration.py`:

```python
PLUGINS = ['netbox_group_review']

PLUGINS_CONFIG = {
    'netbox_group_review': {
        'server_uri': 'ldaps://dc01.example.org',
        'bind_dn': 'CN=svc-netbox,OU=Service Accounts,DC=example,DC=org',
        'bind_password': '...',
        'group_base_dn': 'OU=Groups,DC=example,DC=org',
    },
}
```

Then apply the database changes and restart NetBox and its worker:

```bash
cd /opt/netbox/netbox
python manage.py migrate
sudo systemctl restart netbox netbox-rq
```

## Uninstalling

1. Download the review reports you need to keep.
2. While the plugin is still installed, remove what would break NetBox
   pages once it is gone (bookmarks, change log entries and the like about
   its objects), then optionally its tables:

   ```bash
   cd /opt/netbox/netbox
   python manage.py prepare_group_review_uninstall
   python manage.py migrate netbox_group_review zero
   ```

3. Remove `netbox_group_review` from `PLUGINS` (and `PLUGINS_CONFIG`),
   restart NetBox and its worker, then `pip uninstall netbox-group-review`.

## Documentation

- [Running access reviews](docs/usage.md)
- [Configuration](docs/configuration.md)
- [REST API](docs/api.md)
- [Developer notes](DEVELOPER.md)
- [Changelog](CHANGELOG.md)

## License

Apache 2.0
