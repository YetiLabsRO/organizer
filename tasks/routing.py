from channels.routing import URLRouter
from channels.security.websocket import AllowedHostsOriginValidator
from django.urls import path

from tasks.consumers import TaskEventsConsumer

websocket_urlpatterns = [
    path("ws/tasks/", TaskEventsConsumer.as_asgi()),
]

# Composed into organizer/asgi.py for non-MCP `websocket` scopes under /ws/. A bare URLRouter — not a
# ProtocolTypeRouter — so the MCP app keeps ownership of the ASGI `lifespan` scope.
#
# Wrapped in AllowedHostsOriginValidator: a browser always sends Origin on a WebSocket handshake, and
# the Angular app is served from the same host as the API (edge nginx), so the Origin must match
# ALLOWED_HOSTS, and a handshake with no Origin is refused too. This stops cross-site WebSocket
# hijacking from another origin.
websocket_application = AllowedHostsOriginValidator(URLRouter(websocket_urlpatterns))
