from django.contrib import admin
from django.urls import include, path
from rest_framework.routers import DefaultRouter

from integrations.notion.urls import api_urlpatterns as notion_api_urls
from integrations.notion.urls import browser_urlpatterns as notion_browser_urls
from integrations.volunhub.urls import api_urlpatterns as volunhub_api_urls
from integrations.volunhub.urls import browser_urlpatterns as volunhub_browser_urls
from mcp_server.oauth_views import RegisterClientView, authorization_server_metadata
from tasks.api.auth import (
    ThrottledLoginView,
    ThrottledPasswordResetConfirmView,
    ThrottledPasswordResetView,
    throttle_admin_login,
)
from tasks.views import (
    MainAppView,
    ProjectViewSet,
    TagViewSet,
    TaskCommentViewSet,
    TaskItemViewSet,
    TaskTemplateViewSet,
)

admin.autodiscover()
admin.site.login = throttle_admin_login(admin.site.login)

router = DefaultRouter()
router.register(r'task', TaskItemViewSet)
router.register(r'template', TaskTemplateViewSet)
router.register(r'tag', TagViewSet)
router.register(r'project', ProjectViewSet)
router.register(r'comments', TaskCommentViewSet)

urlpatterns = [
    path('admin/', admin.site.urls),
    path('', MainAppView.as_view(), {}, "index"),
    path('api/', include(router.urls)),
    path('rest-auth/login/', ThrottledLoginView.as_view(), name='rest_login'),
    path('rest-auth/password/reset/', ThrottledPasswordResetView.as_view(), name='rest_password_reset'),
    path(
        'rest-auth/password/reset/confirm/',
        ThrottledPasswordResetConfirmView.as_view(),
        name='rest_password_reset_confirm',
    ),
    path('rest-auth/', include('dj_rest_auth.urls')),

    # Notion sync (integrations/notion/). The DRF endpoints sit under /api/ with everything else;
    # the OAuth callback deliberately does not, because it is a plain browser navigation with no
    # DRF token on it — it recovers the user from the single-use `state` instead.
    path('api/integrations/notion/', include((notion_api_urls, 'notion'), namespace='notion-api')),
    path('integrations/notion/', include((notion_browser_urls, 'notion'), namespace='notion')),

    # VolunHub sync (integrations/volunhub/). Same split as Notion: DRF under /api/, the OAuth
    # callback outside it, recovering the user and the PKCE verifier from `state`.
    path('api/integrations/volunhub/', include((volunhub_api_urls, 'volunhub'), namespace='volunhub-api')),
    path('integrations/volunhub/', include((volunhub_browser_urls, 'volunhub'), namespace='volunhub')),

    # OAuth 2.1 authorization server for the MCP endpoint (django-oauth-toolkit),
    # plus RFC 8414 metadata and RFC 7591 dynamic client registration (mcp_server/oauth_views.py).
    # The /mcp endpoint and the RFC 9728 protected-resource metadata are served by the MCP
    # ASGI app (organizer/asgi.py), not routed here.
    # The advertised issuer is host-only, so pydantic renders it with a trailing slash
    # ("https://host/"). Clients concatenate the well-known suffix onto that issuer, and RFC 8414
    # §3.1 also allows appending the resource path — so serve the same document at every URL a
    # client may build. Missing these makes AS discovery 404, and the client then falls back to
    # the MCP default endpoints (/authorize, /token) at the issuer root.
    path('.well-known/oauth-authorization-server', authorization_server_metadata, name='oauth_as_metadata'),
    path('.well-known/oauth-authorization-server/', authorization_server_metadata),
    path('.well-known/oauth-authorization-server/mcp', authorization_server_metadata),
    path('o/register/', RegisterClientView.as_view(), name='oauth_register'),
    path('o/', include('oauth2_provider.urls', namespace='oauth2_provider')),
]
