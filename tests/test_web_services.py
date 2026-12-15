import os
import subprocess
from unittest.mock import Mock

import pytest
from textual.widgets import Button, DataTable

from src.app import SysAdminApp
from src.modules import performance, web_services
from src.modules.web_sites import CHANGE_SITE, content_revision, render_site


def test_inventory_includes_stopped_web_servers_and_deduplicates_aliases():
    module = web_services.Module(Mock(get_module_config=lambda _: {"web_server": "nginx"}), Mock(), Mock())
    module.executor.run.side_effect = [
        (0, "apache2.service enabled\nhttpd.service alias\nnginx.service enabled\nssh.service enabled\n", ""),
        (0, "Id=apache2.service\nLoadState=loaded\nActiveState=active\n\n"
            "Id=apache2.service\nLoadState=loaded\nActiveState=active\n\n"
            "Id=nginx.service\nLoadState=loaded\nActiveState=inactive\n", ""),
    ]
    assert [(row["unit"], row["active"]) for row in module.installed_services()] == [
        ("apache2.service", "active"), ("nginx.service", "inactive"),
    ]
    assert "ssh.service" not in module.executor.run.call_args.args[0]


def test_nginx_site_transaction_preserves_previous_content_and_link(tmp_path):
    available = tmp_path / "sites-available"
    enabled = tmp_path / "sites-enabled"
    commands = tmp_path / "bin"
    for directory in (available, enabled, commands):
        directory.mkdir()
    target = available / "test.conf"
    link = enabled / "test.conf"
    nginx = commands / "nginx"
    nginx.write_text(
        '#!/bin/bash\n'
        'if [[ -e "$TEST_LINK" ]]; then\n'
        '    grep -q "INVALID" "$TEST_LINK" && exit 1\n'
        '    printf "# configuration file %s:\\n" "$TEST_LINK"\n'
        'fi\n',
        encoding="utf-8",
    )
    systemctl = commands / "systemctl"
    systemctl.write_text(
        '#!/bin/bash\n'
        'if [[ $1 == reload ]] && grep -qs "FAIL_RELOAD" "$TEST_LINK"; then exit 1; fi\n'
        'exit 0\n',
        encoding="utf-8",
    )
    nginx.chmod(0o755)
    systemctl.chmod(0o755)
    script = CHANGE_SITE.replace(
        "export PATH=/usr/sbin:/usr/bin:/sbin:/bin",
        'export PATH="$TEST_BIN:/usr/sbin:/usr/bin:/sbin:/bin"',
    )
    environment = {**os.environ, "TEST_BIN": str(commands), "TEST_LINK": str(link)}

    def change(operation, content="", revision=""):
        return subprocess.run(
            ["bash", "-c", script, "test", operation, str(target), str(link),
             "nginx", revision, "no", ""],
            input=content, capture_output=True, text=True, env=environment,
        )

    assert change("create", "original\n").returncode == 0
    assert link.resolve() == target
    assert change("create", "duplicate\n").returncode != 0
    for invalid in ("INVALID\n", "FAIL_RELOAD\n"):
        assert change("edit", invalid, content_revision("original\n")).returncode != 0
        assert link.read_text() == "original\n"
    assert change("edit", "stale\n", content_revision("previous version\n")).returncode != 0
    assert change("edit", "edited\n", content_revision("original\n")).returncode == 0
    assert link.read_text() == "edited\n"
    link.unlink()
    assert change("edit", "INVALID\n", content_revision("edited\n")).returncode != 0
    assert target.read_text() == "edited\n" and not link.is_symlink()
    assert change("edit", "disabled edit\n", content_revision("edited\n")).returncode == 0
    assert target.read_text() == "disabled edit\n" and not link.is_symlink()
    assert change("delete").returncode == 0
    assert not target.exists() and not link.is_symlink()


def test_proxy_assistant_rejects_config_directives_in_the_destination():
    with pytest.raises(ValueError):
        render_site("nginx", "example.test", 80, upstream="http://127.0.0.1:9000/;include")


@pytest.mark.asyncio
async def test_web_dashboard_controls_the_highlighted_service(monkeypatch, tmp_path):
    config = tmp_path / "config.yaml"
    config.write_text(f"audit_log: {tmp_path / 'audit.jsonl'}\n", encoding="utf-8")
    monkeypatch.setattr(performance.Module, "list_processes", lambda *args, **kwargs: [])
    monkeypatch.setattr(web_services.Module, "installed_services", lambda self: [
        {"unit": "apache2.service", "active": "active", "sub": "running", "enabled": "enabled", "description": "Apache"},
        {"unit": "nginx.service", "active": "inactive", "sub": "dead", "enabled": "enabled", "description": "Nginx"},
    ])
    app = SysAdminApp(config_path=config)
    command = Mock(return_value=(0, "", ""))
    monkeypatch.setattr(app.executor, "run", command)
    async with app.run_test(size=(95, 32)) as pilot:
        await app._show_module_by_index(list(app.registry.get_all()).index("web_services"))
        table = app.query_one("#web_services_table", DataTable)
        assert table.row_count == 2
        table.move_cursor(row=1)
        for operation in ("start", "stop", "restart"):
            app.query_one(f"#web_{operation}", Button).press()
            await pilot.pause()
            command.assert_called_with(["systemctl", operation, "--", "nginx.service"], True)
            table = app.query_one("#web_services_table", DataTable)
            assert table.get_row_at(table.cursor_row)[0] == "nginx.service"


@pytest.mark.asyncio
async def test_web_editor_loads_the_selected_config_before_saving(monkeypatch, tmp_path):
    from textual.widgets import Select, Static, TextArea

    from src.modules import form_choices
    from src.modules.web_sites import SiteLayout

    config = tmp_path / "config.yaml"
    config.write_text(f"audit_log: {tmp_path / 'audit.jsonl'}\n", encoding="utf-8")
    layout = SiteLayout(tmp_path)
    initial = "server { listen 80; }\n"
    site = tmp_path / "test.conf"
    site.write_text(initial, encoding="utf-8")
    monkeypatch.setattr(form_choices, "site_layout", lambda service: layout)
    monkeypatch.setattr(web_services, "site_layout", lambda service: layout)
    monkeypatch.setattr(web_services.Module, "installed_services", lambda self: [
        {"unit": "nginx.service", "active": "inactive", "sub": "dead", "enabled": "enabled", "description": "Nginx"},
    ])
    monkeypatch.setattr(performance.Module, "list_processes", lambda *args, **kwargs: [])
    save = Mock(return_value="Configuración validada")
    monkeypatch.setattr(web_services.Module, "_change_site", save)
    app = SysAdminApp(config_path=config)
    async with app.run_test(size=(100, 35)) as pilot:
        await app._show_module_by_index(list(app.registry.get_all()).index("web_services"))
        app.query_one("#action_site_edit", Button).press()
        for _ in range(30):
            await pilot.pause(0.05)
            matches = list(app.query("#input_site").results(Select))
            if matches and not matches[0].disabled:
                break
        app.query_one("#input_site", Select).value = site.name
        editor = app.query_one("#input_configuracion", TextArea)
        for _ in range(30):
            if not editor.disabled:
                break
            await pilot.pause(0.05)
        assert editor.text == initial
        updated = "server { listen 81; }\n"
        editor.load_text(updated)
        app.query_one("#btn_execute", Button).press()
        await pilot.pause()
        save.assert_called_once_with("edit", "nginx", site.name, updated, revision=content_revision(initial))
        assert "Configuración validada" in str(app.query_one("#content_scroll .status-panel", Static).render())
