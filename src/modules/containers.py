"""
Modulo de gestion de contenedores (Docker/Podman).
"""
import json
import os
import re
import shlex
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Callable
from urllib.request import urlopen

from src.modules.base import BaseModule, ModuleRegistry
from src.utils.system import detect_container_runtime


class Module(BaseModule):
    display_name = "Contenedores"
    name = "containers"
    actions = {
        "list": {"description": "Listar contenedores", "params": {"all": "bool?"}},
        "start": {"description": "Iniciar contenedor", "params": {"name": "str"}},
        "stop": {"description": "Detener contenedor", "params": {"name": "str"}},
        "restart": {"description": "Reiniciar contenedor", "params": {"name": "str"}},
        "logs": {"description": "Ver logs de contenedor", "params": {"name": "str"}},
        "images": {"description": "Listar imagenes", "params": {}},
        "pull_image": {
            "description": "Descargar Imagenes", "params": {"imagen": "str", "etiqueta": "str?"},
            "sensitive_params": ("progress",),
        },
        "run_image": {
            "description": "Arrancar imagen local",
            "params": {
                "imagen": "str", "nombre": "str?", "puertos": "str?",
                "volumenes": "str?", "entorno": "str?", "comando": "str?",
            },
            "sensitive_params": ("entorno", "comando"),
        },
        "prune": {"description": "Eliminar contenedores detenidos", "params": {}},
    }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.runtime = self.module_config.get("runtime", "auto")
        if self.runtime == "auto":
            self.runtime = detect_container_runtime() or "docker"

    def render_summary(self) -> str:
        if not self.runtime:
            return "No se detecto Docker ni Podman instalado."
        # Plantilla cruda para que Docker reciba \t literal y {{...}}
        fmt = r"table {{.Names}}\t{{.Status}}"
        cmd = f"{self.runtime} ps --format '{fmt}'"
        code, out, err = self.run_command(cmd)
        if code == 0:
            return f"Contenedores activos ({self.runtime}):\n{out}"
        return f"Error al obtener contenedores: {err}"

    def action_list(self, all=False) -> str:
        flag = " -a" if str(all).lower() in {"true", "1", "yes", "si"} else ""
        fmt = r"table {{.Names}}\t{{.Image}}\t{{.Status}}"
        cmd = f"{self.runtime} ps{flag} --format '{fmt}'"
        code, out, err = self.run_command(cmd)
        return out if code == 0 else f"Error: {err}"

    def action_start(self, name) -> str:
        code, out, err = self.run_command([self.runtime, "start", "--", name])
        return out if code == 0 else f"Error: {err}"

    def action_stop(self, name) -> str:
        code, out, err = self.run_command([self.runtime, "stop", "--", name])
        return out if code == 0 else f"Error: {err}"

    def action_restart(self, name) -> str:
        code, out, err = self.run_command([self.runtime, "restart", "--", name])
        return out if code == 0 else f"Error: {err}"

    def action_logs(self, name) -> str:
        args = [self.runtime, "logs", "--tail", "50", "--", name]
        code, out, err = self.run_command(args, combine_output=True)
        return out if code == 0 else f"Error: {err or out}"

    def action_images(self) -> str:
        fmt = r"table {{.Repository}}\t{{.Tag}}\t{{.ID}}\t{{.Size}}"
        cmd = f"{self.runtime} images --format '{fmt}'"
        code, out, err = self.run_command(cmd)
        return out if code == 0 else f"Error: {err}"

    def image_catalog(self, refresh: bool = False) -> tuple[list[str], str]:
        """Carga nombres del catálogo oficial y conserva la última copia válida."""
        cache_dir = Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache")
        cache = cache_dir / "sysadmin-tui" / "docker-official-images.json"
        cached = []
        try:
            cached = self._catalog_names(json.loads(cache.read_text(encoding="utf-8")))
        except (OSError, ValueError):
            pass
        if cached and not refresh:
            return cached, "Catálogo local"

        try:
            url = "https://api.github.com/repos/docker-library/official-images/contents/library"
            with urlopen(url, timeout=10) as response:
                entries = json.loads(response.read(1024 * 1024))
            names = self._catalog_names([
                entry.get("name") for entry in entries
                if isinstance(entry, dict) and entry.get("type") == "file"
            ])
            if not names:
                raise ValueError("Catálogo vacío")
        except (OSError, ValueError, TypeError):
            if cached:
                return cached, "Sin conexión al catálogo oficial. Se muestra la copia local."
            return [], "No se pudo cargar el catálogo oficial. Intenta actualizarlo."

        try:
            cache.parent.mkdir(parents=True, exist_ok=True)
            with NamedTemporaryFile(mode="w", encoding="utf-8", dir=cache.parent, delete=False) as output:
                temporary = Path(output.name)
                try:
                    json.dump(names, output)
                    output.close()
                    temporary.replace(cache)
                finally:
                    temporary.unlink(missing_ok=True)
        except OSError:
            return names, "Catálogo oficial cargado. No se pudo guardar la copia local."
        return names, "Catálogo oficial actualizado"

    @staticmethod
    def _catalog_names(entries) -> list[str]:
        if not isinstance(entries, list):
            return []
        return sorted({
            entry for entry in entries
            if isinstance(entry, str) and re.fullmatch(r"[a-z0-9]+(?:[._-][a-z0-9]+)*", entry)
        })

    def action_pull_image(
        self, imagen: str, etiqueta: str = "latest", *,
        progress: Callable[[int], None] | None = None,
    ) -> str:
        if not self._catalog_names([imagen]) or not re.fullmatch(r"[\w][\w.-]{0,127}", etiqueta, re.ASCII):
            raise ValueError("Indica un nombre de imagen oficial y una etiqueta válida.")
        reference = f"docker.io/library/{imagen}:{etiqueta}"
        command = [self.runtime, "pull", reference]
        if progress is None:
            code, out, err = self.run_command(command)
        else:
            layers: dict[str, float] = {}
            last_percent = None

            def update_progress(line: str) -> None:
                nonlocal last_percent
                layer = re.fullmatch(r"([0-9a-f]{12,64}): (.+)", line)
                if not layer:
                    return
                layer_id, status = layer.groups()
                bar = re.match(r"Downloading \[([=> ]+)\]", status)
                if bar:
                    cells = bar[1]
                    layers[layer_id] = cells.count("=") / len(cells)
                elif status in {"Download complete", "Pull complete", "Already exists", "Verifying Checksum"} or status.startswith("Extracting"):
                    layers[layer_id] = 1.0
                elif status in {"Pulling fs layer", "Waiting"}:
                    layers.setdefault(layer_id, 0.0)
                else:
                    return
                percent = min(99, int(100 * sum(layers.values()) / len(layers)))
                if percent != last_percent:
                    progress(percent)
                    last_percent = percent

            code, out, err = self.run_command(command, on_terminal_line=update_progress)
        if code != 0:
            raise RuntimeError(err.strip() or out.strip() or "No se pudo descargar la imagen.")
        return f"Imagen descargada: {reference}"

    def action_run_image(
        self, imagen: str = "", nombre: str = "", puertos: str = "",
        volumenes: str = "", entorno: str = "", comando: str = "",
    ) -> str:
        if not imagen or imagen.startswith("-") or any(char.isspace() for char in imagen):
            raise ValueError("Indica una imagen local válida, por ejemplo alpine:latest.")
        args = [self.runtime, "run", "--detach", "--pull=never"]
        if nombre:
            args.extend(["--name", nombre])
        for flag, values in (("--publish", puertos), ("--volume", volumenes), ("--env", entorno)):
            args.extend(f"{flag}={value}" for value in shlex.split(values))
        args.extend(["--", imagen, *shlex.split(comando)])
        code, out, err = self.run_command(args)
        if code != 0:
            raise RuntimeError(err.strip() or out.strip() or "No se pudo arrancar la imagen.")
        return f"Contenedor iniciado: {out.strip()}"

    def action_prune(self) -> str:
        code, out, err = self.run_command(f"{self.runtime} container prune -f")
        return out if code == 0 else f"Error: {err}"


ModuleRegistry.register(Module)
