import json
from unittest.mock import Mock

import pytest
from textual.widgets import Button, Input, Select, Static

from src.app import SysAdminApp
from src.modules import performance
from src.modules.form_choices import load_choices
from src.ui.screens import PathPicker


def test_profiles_preserve_distinct_dbus_ids_with_the_same_name():
    prefix = "/net/openvpn/v3/configuration/"
    module = Mock(name="network module")
    module.name = "network"
    module.executor.run.return_value = (0, json.dumps({
        prefix + "one": {"name": "perfil de trabajo"},
        prefix + "two": {"name": "perfil de trabajo"},
    }), "")

    assert load_choices(module, "vpn_connect", "config") == [
        ("perfil de trabajo (one)", prefix + "one"),
        ("perfil de trabajo (two)", prefix + "two"),
    ]


def test_session_inventory_uses_session_paths_and_labels():
    prefix = "/net/openvpn/v3/sessions/"
    module = Mock()
    module.name = "network"
    module.executor.run.return_value = (0, f"""
            Path: {prefix}one
     Config name: perfil principal
          Status: Connection, Client connected
            Path: {prefix}two
     Config name: perfil secundario
          Status: Connection, Client connected
    """, "")

    assert load_choices(module, "vpn_disconnect", "session") == [
        ("perfil principal (one)", prefix + "one"),
        ("perfil secundario (two)", prefix + "two"),
    ]


@pytest.mark.asyncio
async def test_selectors_pass_existing_targets_to_actions(monkeypatch, tmp_path):
    config = tmp_path / "config.yaml"
    config.write_text(f"audit_log: {tmp_path / 'audit.jsonl'}\n", encoding="utf-8")
    monkeypatch.setattr(performance.Module, "list_processes", lambda *args, **kwargs: [])
    monkeypatch.setattr("src.app.list_active_services", lambda: [])
    app = SysAdminApp(config_path=config)
    profile = "/net/openvpn/v3/configuration/test-profile"
    docker_runtime = "docker"
    module_calls = []

    def run(command, *args, **kwargs):
        module_calls.append(command)
        if command == ["openvpn3", "configs-list", "--json"]:
            return 0, json.dumps({profile: {"name": "VPN de prueba"}}), ""
        if command == ["openvpn3", "session-start", "--config=VPN de prueba"]:
            assert kwargs["interactive"]
            return 0, "VPN iniciada", ""
        if isinstance(command, list) and command[1:2] == ["ps"]:
            return 0, "detenido\texited\nactivo\trunning", ""
        if command == [docker_runtime, "logs", "--tail", "50", "--", "detenido"]:
            assert kwargs["combine_output"]
            return 0, "[servicio] log\nsegunda línea\n", ""
        if isinstance(command, list) and command[0] == "mysql":
            return 0, "catalogo con espacios\n", ""
        return 0, "", ""

    monkeypatch.setattr(app.executor, "run", run)
    monkeypatch.setattr("src.modules.containers.detect_container_runtime", lambda: docker_runtime)
    monkeypatch.setattr("src.modules.databases.service_is_active", lambda _name: False)

    async with app.run_test(size=(115, 35)) as pilot:
        modules = list(app.registry.get_all())
        await app._show_module_by_index(modules.index("network"))
        app.state = "form"
        await app._show_form("vpn_connect")
        select = app.query_one("#input_config", Select)
        select.focus()
        await pilot.press("enter", "down", "enter")
        if select.is_blank():
            await pilot.press("enter", "down", "enter")
        assert select.value == profile
        await app._execute_current_action()
        assert ["openvpn3", "session-start", "--config=VPN de prueba"] in module_calls

        await app._show_module_by_index(modules.index("containers"))
        app.state = "form"
        await app._show_form("logs")
        app.query_one("#input_name", Select).value = "detenido"
        await app._execute_current_action()
        assert "[servicio] log" in str(app.query_one("#content_scroll .status-panel", Static).render())

        await app._show_module_by_index(modules.index("databases"))
        app.state = "form"
        await app._show_form("restore")
        database = app.query_one("#input_db", Select)
        assert database.disabled
        app.query_one("#input_engine", Select).value = "mysql"
        for _ in range(20):
            if not database.disabled:
                break
            await pilot.pause(0.05)
        database.value = "catalogo con espacios"

        app.query_one("#pick_file", Button).press()
        await pilot.pause()
        assert isinstance(app.screen, PathPicker)
        app.screen.dismiss(str(tmp_path / "backup de prueba.sql"))
        await pilot.pause()
        assert app.query_one("#input_file", Input).value.endswith("backup de prueba.sql")
