"""Cached client observations preserve the router's active and registered flags."""
from custom_components.keenetic_router_pro.client_snapshot import project_hosts


def test_projection_preserves_inactive_registered_hosts_and_limits_fields():
    rows = [{"mac": "test", "active": False, "registered": True, "name": "TV", "ip": "", "other": 123}]
    assert project_hosts(rows) == [{"mac": "test", "active": False, "registered": True, "name": "TV", "ip": ""}]
