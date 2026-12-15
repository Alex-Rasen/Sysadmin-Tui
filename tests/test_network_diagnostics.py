import json
from unittest.mock import Mock

import pytest
from textual.widgets import Button, Static

from src.app import SysAdminApp
from src.modules import network, performance
from src.modules.network_diagnostics import InterfaceReport, NetworkRepair
from src.ui.screens import NetworkDiagnosticScreen


INTERFACE = "eth-test"
PROFILE_UUID = "916f153b-6c05-4210-a93f-bf255f2c75cf"


def diagnostic_module(*, up=False, managed=False, carrier=True, addresses=()):
    module = network.Module(Mock(get_module_config=lambda _: {}), Mock(), Mock())
    mutations = []

    def run(command, use_sudo=False, **_):
        if use_sudo:
            mutations.append(command)
            return 0, "", ""
        if command[:4] == ["ip", "-j", "-details", "address"]:
            return 0, json.dumps([{
                "ifindex": 7,
                "link_type": "ether",
                "flags": (["UP", "LOWER_UP"] if carrier else ["UP"]) if up else [],
                "operstate": "UP" if up and carrier else "DOWN",
                "addr_info": list(addresses),
            }]), ""
        if command[0:2] == ["ip", "-j"]:
            return 0, "[]", ""
        if command[0] == "resolvectl":
            return 0, f"Link 7 ({INTERFACE}):", ""
        if command[0] == "nmcli" and managed:
            if command[-1] == "--active":
                return 0, f"{PROFILE_UUID}:{INTERFACE}:/etc/NetworkManager/system-connections/test.nmconnection\n", ""
            return 0, "100 (connected)\nethernet\n", ""
        return 127, "", ""

    module.executor.run.side_effect = run
    return module, mutations


def test_disabled_link_is_diagnosed_before_privileged_repair():
    module, changes = diagnostic_module()
    report = module.diagnose_interface(INTERFACE)
    assert "desactivada administrativamente" in str(report)
    assert report.repair.label == "Habilitar la interfaz"
    assert changes == []
    with pytest.raises(ValueError, match="diagnóstico cambió"):
        module.action_repair_interface(INTERFACE, revision="obsolete")
    assert changes == []
    module.action_repair_interface(INTERFACE, revision=report.revision())
    assert changes == [["ip", "link", "set", "dev", INTERFACE, "up"]]


def test_active_profile_is_reapplied_only_if_link_has_carrier():
    module, changes = diagnostic_module(up=True, managed=True)
    report = module.diagnose_interface(INTERFACE)
    assert report.repair.may_interrupt
    assert report.repair.command == (
        "nmcli", "--wait", "25", "connection", "up", "uuid", PROFILE_UUID, "ifname", INTERFACE,
    )
    assert not changes

    cable_disconnected, changes = diagnostic_module(up=True, managed=True, carrier=False)
    report = cable_disconnected.diagnose_interface(INTERFACE)
    assert "no hay enlace" in str(report)
    assert report.repair is None
    assert not changes


def test_ipv6_only_and_no_default_route_do_not_trigger_repair():
    module, changes = diagnostic_module(up=True, addresses=[{
        "family": "inet6", "local": "2001:db8::123", "prefixlen": 64, "scope": "global",
    }])
    report = module.diagnose_interface(INTERFACE)
    assert "2001:db8::123/64" in str(report)
    assert "puede funcionar sin ella" in str(report)
    assert report.repair is None
    assert not changes


@pytest.mark.asyncio
async def test_diagnostic_screen_rechecks_after_explicit_repair(monkeypatch, tmp_path):
    config = tmp_path / "config.yaml"
    config.write_text(f"audit_log: {tmp_path / 'audit.jsonl'}\n", encoding="utf-8")
    monkeypatch.setattr(performance.Module, "list_processes", lambda *args, **kwargs: [])
    app = SysAdminApp(config_path=config)
    repair = NetworkRepair("Habilitar la interfaz", ("ip", "link", "set", "dev", INTERFACE, "up"))
    before = InterfaceReport(7, ("Interfaz desactivada.",), repair)
    after = InterfaceReport(7, ("Interfaz habilitada.",), None)
    module = Mock()
    module.diagnose_interface.side_effect = [before, after]
    module.execute_action.return_value = "Reparación aplicada."
    async with app.run_test(size=(90, 32)) as pilot:
        await app.push_screen(NetworkDiagnosticScreen(module, INTERFACE))
        await pilot.pause()
        screen = app.screen
        await screen.workers.wait_for_complete()
        button = screen.query_one("#network_diagnostic_repair", Button)
        assert button.display
        module.execute_action.assert_not_called()
        button.press()
        await pilot.pause()
        await screen.workers.wait_for_complete()
        module.execute_action.assert_called_once_with(
            "repair_interface", {"interface": INTERFACE, "revision": before.revision()},
        )
        assert screen.report == after
        assert not button.display
        assert "Reparación aplicada" in str(screen.query_one("#network_diagnostic_status", Static).render())
