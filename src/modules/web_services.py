"""Inventario, control de servicios y configuración de sitios web."""
import re
from pathlib import Path

from src.modules.base import BaseModule, ModuleRegistry
from src.modules.web_sites import CHANGE_SITE, content_revision, render_site, site_filename, site_layout
from src.utils.system import detect_web_server


WEB_UNITS = re.compile(
    r"(?:nginx|apache2|httpd|caddy|lighttpd|openresty|haproxy|traefik|lsws|lshttpd|varnish|unit|tomcat[0-9]*)(?:@[^\s/]+)?\.service"
)


class Module(BaseModule):
    display_name = "Servicios Web"
    name = "web_services"
    actions = {
        "start": {"description": "Iniciar servicio web", "params": {"service": "str?"}, "show_in_dashboard": False},
        "stop": {"description": "Detener servicio web", "params": {"service": "str?"}, "show_in_dashboard": False},
        "restart": {"description": "Reiniciar servicio web", "params": {"service": "str?"}, "show_in_dashboard": False},
        "reload": {"description": "Recargar configuración", "params": {"service": "str?"}, "show_in_dashboard": False},
        "status": {"description": "Estado del servicio", "params": {"service": "str?"}, "show_in_dashboard": False},
        "config_check": {"description": "Verificar configuración", "params": {"service": "str"}},
        "site_list": {"description": "Listar vhosts", "params": {"service": "str"}},
        "site_create": {
            "description": "Crear vhost",
            "params": {"service": "str", "dominio": "str", "raiz": "str", "puerto": "int?"},
        },
        "proxy_create": {
            "description": "Crear proxy inverso",
            "params": {"service": "str", "dominio": "str", "destino": "str", "puerto": "int?"},
        },
        "site_show": {"description": "Ver configuración de vhost", "params": {"service": "str", "site": "str"}},
        "site_edit": {
            "description": "Editar vhost",
            "params": {"service": "str", "site": "str", "configuracion": "str"},
            "sensitive_params": ("configuracion",),
        },
        "site_delete": {"description": "Eliminar vhost", "params": {"service": "str", "site": "str"}},
        "logs_error": {"description": "Ver logs de error", "params": {"service": "str?", "lines": "int?"}},
        "logs_access": {"description": "Ver logs de acceso", "params": {"service": "str?", "lines": "int?"}},
        "cert_renew": {"description": "Renovar certificados Let's Encrypt", "params": {}},
    }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.web_server = self.module_config.get("web_server", "auto")
        if self.web_server == "auto":
            self.web_server = detect_web_server() or "nginx"

    def _checked(self, args: list[str], *, sudo: bool = False, input_text: str | None = None) -> str:
        code, out, err = self.run_command(args, use_sudo=sudo, input_text=input_text)
        if code:
            raise RuntimeError((err or out).strip() or f"El comando terminó con código {code}.")
        return out.strip()

    def installed_services(self) -> list[dict[str, str]]:
        configured = self.module_config.get("services", [])
        if isinstance(configured, str):
            configured = [configured]
        explicit = {unit.removesuffix(".service") + ".service" for unit in [self.web_server, *configured]}
        output = self._checked(["systemctl", "list-unit-files", "--type=service", "--no-legend", "--no-pager"])
        units = set()
        for line in output.splitlines():
            parts = line.split()
            if not parts:
                continue
            unit = parts[0]
            if "@." not in unit and (unit in explicit or WEB_UNITS.fullmatch(unit)):
                units.add(unit)
        if not units:
            return []
        records = self._checked([
            "systemctl", "show", "--no-pager", "--property=Id,Description,LoadState,ActiveState,SubState,UnitFileState",
            "--", *sorted(units),
        ])
        services = {}
        for record in re.split(r"\n\s*\n", records):
            values = dict(line.split("=", 1) for line in record.splitlines() if "=" in line)
            unit = values.get("Id", "")
            if unit and values.get("LoadState") != "not-found":
                services[unit] = {
                    "unit": unit, "active": values.get("ActiveState", ""), "sub": values.get("SubState", ""),
                    "description": values.get("Description") or unit, "enabled": values.get("UnitFileState", ""),
                }
        return [services[unit] for unit in sorted(services)]

    def render_summary(self) -> str:
        return "\n".join(f"{row['unit']}: {row['active']}" for row in self.installed_services()) or "Sin servicios web instalados."

    def _service(self, service: str | None = None) -> str:
        name = (service or self.web_server).removesuffix(".service")
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.@:-]*", name):
            raise ValueError("Selecciona un servicio web válido.")
        return name

    def _control(self, operation: str, service: str | None, message: str) -> str:
        unit = f"{self._service(service)}.service"
        self._checked(["systemctl", operation, "--", unit], sudo=True)
        return f"{unit}: {message}"

    def action_start(self, service=None) -> str:
        return self._control("start", service, "iniciado")

    def action_stop(self, service=None) -> str:
        return self._control("stop", service, "detenido")

    def action_restart(self, service=None) -> str:
        return self._control("restart", service, "reiniciado")

    def action_reload(self, service=None) -> str:
        return self._control("reload", service, "recargado")

    def action_status(self, service=None) -> str:
        unit = f"{self._service(service)}.service"
        code, out, err = self.run_command(["systemctl", "status", "--no-pager", "--", unit])
        if code not in {0, 3}:
            raise RuntimeError((err or out).strip() or "No se pudo consultar el estado.")
        return out.strip()

    def action_config_check(self, service=None) -> str:
        server = self._service(service)
        commands = {
            "nginx": ["nginx", "-t"],
            "apache2": ["apache2ctl", "configtest"],
            "httpd": ["apachectl", "configtest"],
            "caddy": ["caddy", "validate", "--config", "/etc/caddy/Caddyfile", "--adapter", "caddyfile"],
        }
        if server not in commands:
            raise ValueError("No hay un validador de configuración configurado para este servicio.")
        self._checked(commands[server], sudo=True)
        return f"Configuración de {server} válida."

    def _layout(self, service: str):
        layout = site_layout(self._service(service))
        if layout is None:
            raise ValueError("No se encontró una disposición compatible de vhosts para este servicio.")
        return layout

    def site_choices(self, service: str) -> list[tuple[str, str]]:
        layout = self._layout(service)
        options = []
        for path in sorted(layout.directory.iterdir()):
            if path.name.startswith(".") or path.is_symlink() or not path.is_file():
                continue
            if (service != "nginx" or layout.enabled is None) and path.suffix != ".conf":
                continue
            try:
                site_filename(path.name)
            except ValueError:
                continue
            enabled = layout.enabled is None or any(link.resolve() == path for link in layout.enabled.iterdir() if link.is_symlink())
            options.append((f"{path.name} · {'habilitado' if enabled else 'deshabilitado'}", path.name))
        return options

    def action_site_list(self, service=None) -> str:
        server = self._service(service)
        choices = self.site_choices(server)
        return "\n".join(label for label, _ in choices) or "Sin archivos de vhost."

    def _site_path(self, service: str, site: str) -> Path:
        layout = self._layout(service)
        path = layout.directory / site_filename(site)
        if (service != "nginx" or layout.enabled is None) and path.suffix != ".conf":
            raise ValueError("El nombre de vhost debe terminar en .conf.")
        return path

    def read_site(self, service: str, site: str) -> tuple[str, str]:
        path = self._site_path(self._service(service), site)
        if path.is_symlink() or not path.is_file():
            raise ValueError("El archivo no existe o es un enlace.")
        try:
            with path.open(encoding="utf-8", newline="") as file:
                content = file.read()
            return content, content_revision(content)
        except PermissionError:
            revision = self._checked(["sha256sum", "--", str(path)], sudo=True).split()[0]
            code, content, err = self.run_command(["cat", "--", str(path)], use_sudo=True)
            if code != 0:
                raise RuntimeError(err.strip() or "No se pudo leer el vhost.")
            return content, revision

    def action_site_show(self, service: str, site: str) -> str:
        return self.read_site(service, site)[0]

    def _change_site(
        self, operation: str, service: str, site: str, content: str = "",
        *, revision: str = "", proxy: bool = False, scheme: str = "",
    ) -> str:
        server = self._service(service)
        layout = self._layout(server)
        path = self._site_path(server, site)
        link = None
        if layout.enabled:
            matches = [entry for entry in layout.enabled.iterdir() if entry.is_symlink() and entry.resolve() == path]
            if len(matches) > 1 or (matches and operation == "create"):
                raise ValueError("El sitio tiene enlaces de activación existentes o ambiguos.")
            link = matches[0] if matches else layout.enabled / path.name
        self._checked(
            ["bash", "-c", CHANGE_SITE, "sysadmin-tui-vhost", operation, str(path),
             str(link) if link else "", server, revision, "yes" if proxy else "no", scheme],
            sudo=True, input_text=content,
        )
        return f"Configuración validada: {path}"

    def _create(self, service: str, domain: str, port: int, *, root: str = "", upstream: str = "") -> str:
        server = self._service(service)
        if server in {"apache2", "httpd"} and int(port) != 80:
            raise ValueError("El asistente usa el puerto 80 en Apache. Puedes ajustar otros puertos en la configuración del servidor.")
        filename, content, proxy, scheme = render_site(server, domain, port, root=root, upstream=upstream)
        return self._change_site("create", server, filename, content, proxy=proxy, scheme=scheme)

    def action_site_create(self, service: str, dominio: str, raiz: str, puerto=80) -> str:
        return self._create(service, dominio, puerto, root=raiz)

    def action_proxy_create(self, service: str, dominio: str, destino: str, puerto=80) -> str:
        return self._create(service, dominio, puerto, upstream=destino)

    def action_site_edit(self, service: str, site: str, configuracion: str, *, revision: str = "") -> str:
        if not configuracion.strip():
            raise ValueError("El archivo de configuración no puede quedar vacío.")
        return self._change_site("edit", service, site, configuracion, revision=revision)

    def action_site_delete(self, service: str, site: str) -> str:
        self._change_site("delete", service, site)
        return f"Vhost eliminado: {site}"

    def _logs(self, kind: str, lines: int, service: str | None) -> str:
        server = self._service(service)
        paths = {
            "nginx": f"/var/log/nginx/{kind}.log",
            "apache2": f"/var/log/apache2/{kind}.log",
            "httpd": f"/var/log/httpd/{kind}_log",
        }
        if server not in paths and kind == "access":
            raise ValueError("No hay una ruta de log de acceso conocida para este servicio.")
        args = ["tail", "-n", str(lines), "--", paths[server]] if server in paths else [
            "journalctl", "--no-pager", "--priority=err", "-n", str(lines), "-u", f"{server}.service",
        ]
        return self._checked(args, sudo=True)

    def action_logs_error(self, lines=50, service=None) -> str:
        return self._logs("error", lines, service)

    def action_logs_access(self, lines=50, service=None) -> str:
        return self._logs("access", lines, service)

    def action_cert_renew(self) -> str:
        self._checked(["certbot", "renew", "--quiet"], sudo=True)
        return "Renovación de certificados completada."


ModuleRegistry.register(Module)
