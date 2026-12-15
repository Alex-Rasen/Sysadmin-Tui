"""Búsqueda e instalación de paquetes de los repositorios APT configurados."""
import re
from shutil import which

from src.modules.base import BaseModule, ModuleRegistry


PACKAGE_NAME = re.compile(r"[a-z0-9][a-z0-9+.-]+(?::[a-z0-9][a-z0-9-]*)?")
VIEW_PARAMS = ("view_output", "sudo_password")


class Module(BaseModule):
    display_name = "Instalador de paquetes"
    name = "packages"
    actions = {
        "update": {"description": "Actualizar índice APT", "params": {}, "sensitive_params": VIEW_PARAMS},
        "search": {"description": "Buscar paquetes", "params": {"busqueda": "str"}, "sensitive_params": VIEW_PARAMS},
        "install": {
            "description": "Instalar paquete seleccionado",
            "params": {"paquete": "str"},
            "show_in_dashboard": False,
            "sensitive_params": VIEW_PARAMS,
        },
    }

    def render_summary(self) -> str:
        return "Instalador de paquetes APT"

    def _run_apt(self, args: list[str], *, view_output=None, sudo_password=None) -> str:
        if not which(args[0]):
            raise RuntimeError(f"No se encontró {args[0]}. Este módulo requiere APT.")
        if view_output is not None:
            if args[0] == "apt":
                args = [args[0], "-o", "APT::Status-Fd=1", "-o", "Dpkg::Use-Pty=0", *args[1:]]
            code, out, err = self.run_command(
                args, use_sudo=True, sudo_user="root",
                view_output=view_output, sudo_password=sudo_password,
                environment={"DEBIAN_FRONTEND": "noninteractive"} if args[0] == "apt" else None,
            )
        else:
            code, out, err = self.run_command(args, use_sudo=True, sudo_user="root")
        if code != 0:
            raise RuntimeError(err.strip() or out.strip() or f"{args[0]} terminó con código {code}.")
        return out.strip()

    def action_update(self, *, view_output=None, sudo_password=None) -> str:
        output = self._run_apt(["apt", "update"], view_output=view_output, sudo_password=sudo_password)
        return "Índice de paquetes actualizado." if view_output else output or "Índice de paquetes actualizado."

    def action_search(self, busqueda: str, *, view_output=None, sudo_password=None) -> str:
        term = busqueda.strip()
        if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9+.-]*", term):
            raise ValueError("Escribe un nombre de paquete o parte de su nombre.")
        pattern = term.replace(".", "[.]").replace("+", "[+]")
        return self._run_apt(
            ["apt-cache", "search", "--names-only", "--", pattern],
            view_output=view_output, sudo_password=sudo_password,
        )

    def action_install(self, paquete: str, *, view_output=None, sudo_password=None) -> str:
        if not PACKAGE_NAME.fullmatch(paquete):
            raise ValueError("Selecciona un nombre de paquete válido.")
        self._run_apt(
            ["apt", "install", "-y", "--no-remove", "-o", "Dpkg::Options::=--force-confdef",
             "-o", "Dpkg::Options::=--force-confold", "--", paquete],
            view_output=view_output, sudo_password=sudo_password,
        )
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
