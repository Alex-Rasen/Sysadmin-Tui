import io
from unittest.mock import Mock

import pytest

from src.config import AppConfig
from src.executor import CommandExecutor
from src.modules import containers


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
