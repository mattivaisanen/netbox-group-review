from netbox.api.routers import NetBoxRouter

from . import views

router = NetBoxRouter()
router.register('groups', views.ADGroupViewSet)
router.register('accounts', views.ADAccountViewSet)
router.register('memberships', views.GroupMembershipViewSet)
router.register('reviews', views.ReviewCampaignViewSet)

urlpatterns = router.urls
