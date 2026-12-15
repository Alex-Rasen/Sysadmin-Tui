import io
from threading import Event
from unittest.mock import AsyncMock, Mock

import pytest
from textual.app import App
from textual.widgets import Button, DataTable, ProgressBar, Select

from src.app import SysAdminApp
from src.config import AppConfig
from src.executor import CommandExecutor
from src.modules import containers, performance


def test_official_catalog_uses_last_valid_cache(monkeypatch, tmp_path):
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path))
    response = b'[{"type":"file","name":"alpine"},{"type":"file","name":"../unsafe"}]'
    request = Mock(return_value=io.BytesIO(response))
    monkeypatch.setattr(containers, "urlopen", request)
    module = containers.Module(AppConfig.load(), Mock(), Mock())

    assert module.image_catalog()[0] == ["alpine"]
    request.assert_called_once()
    request.side_effect = OSError("offline")
    assert module.image_catalog()[0] == ["alpine"]
    request.assert_called_once()
    names, status = module.image_catalog(refresh=True)
    assert names == ["alpine"]
    assert "copia local" in status


def test_download_and_run_use_same_runtime_and_literal_arguments(monkeypatch):
    monkeypatch.setattr(containers, "detect_container_runtime", lambda: "docker")
    config = AppConfig.load()
    executor = Mock()
    executor.run.return_value = (0, "test-id", "")
    logger = Mock()
    module = containers.Module(config, executor, logger)

    module.execute_action("pull_image", {"imagen": "alpine", "etiqueta": "3.22"})
    executor.run.assert_called_once_with(["docker", "pull", "docker.io/library/alpine:3.22"], False)

    module.execute_action("run_image", {
        "imagen": "alpine:3.22",
        "nombre": "prueba",
        "puertos": "127.0.0.1:8080:80",
        "volumenes": '"/mi carpeta:/data:ro"',
        "entorno": 'CLAVE="valor ; *"',
        "comando": "sleep 60",
    })
    args, use_sudo = executor.run.call_args.args
    assert args == [
        "docker", "run", "--detach", "--pull=never", "--name", "prueba",
        "--publish=127.0.0.1:8080:80", "--volume=/mi carpeta:/data:ro",
        "--env=CLAVE=valor ; *", "--", "alpine:3.22", "sleep", "60",
    ]
    assert CommandExecutor(config)._build_args(args, use_sudo) == args
    assert "entorno" not in logger.log.call_args.args[3]
    assert "comando" not in logger.log.call_args.args[3]

    executor.run.return_value = (1, "", "manifest unknown")
    with pytest.raises(RuntimeError, match="manifest unknown"):
        module.execute_action("pull_image", {"imagen": "alpine", "etiqueta": "inexistente"})


def test_terminal_output_preserves_download_updates():
    executor = CommandExecutor(AppConfig.load())
    updates = []
    code, _, error = executor.run_with_terminal_output(
        ["/bin/printf", "\x1b[2K\rfirst\r\x1b[1Asecond\nlast"], False, updates.append,
    )
    assert (code, error) == (0, "")
    assert updates == ["first", "second", "last"]


@pytest.mark.asyncio
async def test_pull_progress_survives_module_navigation(monkeypatch, tmp_path):
    release = Event()
    remote_pull_started = Event()
    config = tmp_path / "config.yaml"
    config.write_text(f"audit_log: {tmp_path / 'audit.jsonl'}\n", encoding="utf-8")
    monkeypatch.setattr(containers.Module, "image_catalog", lambda self, refresh=False: (["alpine"], "Catálogo local"))
    monkeypatch.setattr(performance.Module, "list_processes", lambda *args, **kwargs: [])
    monkeypatch.setattr("src.app.list_active_services", lambda: [])

    def pull(_self, args, _sudo, on_line):
        assert args[1:] == ["pull", "docker.io/library/alpine:latest"]
        on_line("123456abcdef: Pulling fs layer")
        on_line("123456abcdef: Downloading [====    ] 1MB/2MB")
        remote_pull_started.set()
        assert release.wait(8)
        on_line("123456abcdef: Pull complete")
        return 0, "", ""

    def images(_self):
        return "REPOSITORY  TAG  IMAGE ID  SIZE\nalpine  latest  abcdef  2MB" if release.is_set() else ""

    monkeypatch.setattr(CommandExecutor, "run_with_terminal_output", pull)
    monkeypatch.setattr(containers.Module, "action_images", images)
    quit_app = AsyncMock()
    monkeypatch.setattr(App, "action_quit", quit_app)
    app = SysAdminApp(config_path=config)
    async with app.run_test(size=(110, 35)) as pilot:
        modules = list(app.registry.get_all())
        try:
            await app._show_module_by_index(modules.index("containers"))
            app.query_one("#action_pull_image", Button).press()
            await pilot.pause()
            app.query_one("#image_catalog", Select).value = "alpine"
            app.query_one("#btn_pull_image", Button).press()
            for _ in range(20):
                await pilot.pause(0.05)
                if remote_pull_started.is_set():
                    break
            bar = app.query_one("#image_pull_progress", ProgressBar)
            assert remote_pull_started.is_set()
            assert bar.progress == 50

            await app._show_module_by_index(modules.index("network"))
            await pilot.resize_terminal(30, 35)
            await pilot.pause()
            assert app.image_pull_active
            assert bar.region.height > 0
            assert bar.query_one("PercentageStatus").region.right <= app.screen.size.width
            assert bar.progress == 50

            await pilot.resize_terminal(110, 35)
            await app._show_module_by_index(modules.index("containers"))
            await pilot.pause()
            table = app.query_one("#container_images_table", DataTable)
            assert table.row_count == 0
            await app.action_quit()
            quit_app.assert_not_awaited()
            release.set()
            await app.workers.wait_for_complete()
            await pilot.pause()
            assert not app.image_pull_active
            assert bar.progress == 100
            assert table.get_row_at(0)[:2] == ["alpine", "latest"]
            quit_app.assert_awaited_once()
        finally:
            release.set()
