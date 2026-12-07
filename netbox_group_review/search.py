from netbox.search import SearchIndex

from .models import ADAccount, ADGroup


class ADGroupIndex(SearchIndex):
    model = ADGroup
    fields = (
        ('name', 100),
        ('distinguished_name', 300),
        ('description', 500),
    )
    display_attrs = ('description',)


class ADAccountIndex(SearchIndex):
    model = ADAccount
    fields = (
        ('sam_account_name', 100),
        ('display_name', 150),
        ('user_principal_name', 200),
        ('email', 200),
        ('distinguished_name', 300),
    )
    display_attrs = ('display_name', 'account_type')


indexes = (ADGroupIndex, ADAccountIndex)
