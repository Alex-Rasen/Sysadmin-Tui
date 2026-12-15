"""Búsqueda e instalación de paquetes de los repositorios APT configurados."""
import re
from shutil import which

from src.modules.base import BaseModule, ModuleRegistry


PACKAGE_NAME = re.compile(r"[a-z0-9][a-z0-9+.-]+(?::[a-z0-9][a-z0-9-]*)?")


class Module(BaseModule):
    display_name = "Instalador de paquetes"
    name = "packages"
    actions = {
        "update": {"description": "Actualizar índice APT", "params": {}},
        "search": {"description": "Buscar paquetes", "params": {"busqueda": "str"}},
        "install": {
            "description": "Instalar paquete seleccionado",
            "params": {"paquete": "str"},
            "show_in_dashboard": False,
        },
    }

    def render_summary(self) -> str:
        return "Instalador de paquetes APT"

    def _run_apt(self, args: list[str], *, interactive: bool = False) -> str:
        if not which(args[0]):
            raise RuntimeError(f"No se encontró {args[0]}. Este módulo requiere APT.")
        code, out, err = self.run_command(
            args, use_sudo=True, sudo_user="root", interactive=interactive,
        )
        if code != 0:
            raise RuntimeError(err.strip() or out.strip() or f"{args[0]} terminó con código {code}.")
        return out.strip()

    def action_update(self) -> str:
        return self._run_apt(["apt", "update"]) or "Índice de paquetes actualizado."

    def action_search(self, busqueda: str) -> str:
        term = busqueda.strip()
        if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9+.-]*", term):
            raise ValueError("Escribe un nombre de paquete o parte de su nombre.")
        pattern = term.replace(".", "[.]").replace("+", "[+]")
        return self._run_apt(["apt-cache", "search", "--names-only", "--", pattern])

    def action_install(self, paquete: str) -> str:
        if not PACKAGE_NAME.fullmatch(paquete):
            raise ValueError("Selecciona un nombre de paquete válido.")
        self._run_apt(["apt", "install", "--no-remove", "--", paquete], interactive=True)
        return f"Paquete disponible: {paquete}"

    @staticmethod
    def search_results(output: str) -> list[tuple[str, str]]:
        results = {}
        for line in output.splitlines():
            package, separator, description = line.partition(" - ")
            if separator and PACKAGE_NAME.fullmatch(package):
                results[package] = description
        return [(f"{package} — {description}", package) for package, description in results.items()]


ModuleRegistry.register(Module)
