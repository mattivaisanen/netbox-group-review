from django.urls import include, path
from utilities.urls import get_model_urls

from . import views

urlpatterns = [
    path('groups/', include(get_model_urls('netbox_group_review', 'adgroup', detail=False))),
    path('groups/<int:pk>/', include(get_model_urls('netbox_group_review', 'adgroup'))),
    path('groups/sync/', views.SyncNowView.as_view(), name='sync_now'),

    path('accounts/<int:pk>/', include(get_model_urls('netbox_group_review', 'adaccount'))),

    path('reviews/', include(get_model_urls('netbox_group_review', 'reviewcampaign', detail=False))),
    path('reviews/<int:pk>/', include(get_model_urls('netbox_group_review', 'reviewcampaign'))),
]
