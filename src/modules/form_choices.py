"""Inventarios de sólo lectura para los formularios interactivos."""
import json
import re
from pathlib import Path

from src.utils.system import list_active_services
from src.modules.web_sites import site_layout

# Los formularios de creación conservan los nombres nuevos como texto.
CHOICE_FIELDS = {
    "containers": {"name": "Contenedor", "imagen": "Imagen local"},
    "network": {"interface": "Interfaz", "config": "Perfil importado", "session": "Sesión VPN"},
    "web_services": {"service": "Servicio web", "site": "Vhost"},
    "databases": {"engine": "Motor", "db": "Base de datos"},
    "backups": {"engine": "Motor", "db": "Base de datos", "file": "Copia de seguridad"},
    "storage": {"device": "Dispositivo"},
    "users": {"username": "Usuario existente", "shell": "Shell"},
    "virtualization": {"name": "Máquina virtual"},
    "performance": {"key": "Parámetro sysctl", "extra_services": "Servicios adicionales", "keep_services": "Servicios que se conservarán"},
    "firewall": {"proto": "Protocolo"},
    "api_microservices": {"method": "Método HTTP"},
}

EDITABLE_CHOICES = {
    ("network", "host"): "Hosts conocidos",
    ("api_microservices", "url"): "Endpoints configurados",
}

PATH_FIELDS = {
    ("network", "config_path"),
    ("databases", "file"),
    ("automation", "path"),
    ("storage", "mountpoint"),
    ("web_services", "raiz"),
}

MULTIPLE_CHOICES = {"extra_services", "keep_services"}
VPN_CONFIG_PREFIX = "/net/openvpn/v3/configuration/"
VPN_SESSION_PREFIX = "/net/openvpn/v3/sessions/"


def choice_label(module, action: str, field: str) -> str | None:
    if module == "users" and action == "add_user" and field == "username":
        return None
    if module == "storage" and action == "umount" and field == "mountpoint":
        return "Punto de montaje"
    return CHOICE_FIELDS.get(module, {}).get(field)


def _query(module, *args: str, use_sudo: bool = False, sudo_user: str | None = None) -> str:
    sudo_options = {"sudo_user": sudo_user} if sudo_user else {}
    code, out, err = module.executor.run(
        list(args), use_sudo=use_sudo, timeout=None if use_sudo else 8, **sudo_options,
    )
    if code != 0:
        raise RuntimeError((err or out).strip() or f"No se pudo consultar {args[0]}.")
    return out


def _values(values) -> list[tuple[str, str]]:
    return [(value, value) for value in sorted(set(filter(None, values)), key=str.casefold)]


def vpn_profiles(module) -> list[tuple[str, str]]:
    try:
        profiles = json.loads(_query(module, "openvpn3", "configs-list", "--json"))
    except (RuntimeError, ValueError):
        output = _query(module, "openvpn3", "configs-list", "--verbose")
        records = re.split(r"(?m)^-{5,}\s*$", output)
        profiles = {}
        for record in records:
            lines = record.strip().splitlines()
            if len(lines) >= 3 and lines[0].startswith(VPN_CONFIG_PREFIX):
                name = re.split(r"\s{2,}", lines[2].strip(), maxsplit=1)[0]
                profiles[lines[0].strip()] = {"name": name}
    if not isinstance(profiles, dict):
        raise ValueError("Formato de perfiles OpenVPN 3 no reconocido.")
    return [
        (entry["name"], path) for path, entry in profiles.items()
        if path.startswith(VPN_CONFIG_PREFIX) and isinstance(entry, dict) and entry.get("name")
    ]


def _vpn_profiles(module) -> list[tuple[str, str]]:
    entries = vpn_profiles(module)
    counts = {}
    for name, _ in entries:
        counts[name] = counts.get(name, 0) + 1
    return sorted(
        ((f"{name} ({path.rsplit('/', 1)[-1]})" if counts[name] > 1 else name, path)
         for name, path in entries),
        key=lambda entry: entry[0].casefold(),
    )


def _vpn_sessions(module) -> list[tuple[str, str]]:
    output = _query(module, "openvpn3", "sessions-list")
    sessions = []
    records = re.split(rf"(?m)^[ \t]*(?:Session )?Path:[ \t]*({VPN_SESSION_PREFIX}\S+)", output)
    for path, details in zip(records[1::2], records[2::2]):
        config = re.search(r"(?m)^\s*Config name:\s*([^\n]+)", details)
        session_id = path.rsplit("/", 1)[-1]
        sessions.append((f"{config[1].strip()} ({session_id})" if config else session_id, path))
    return sessions


def _container_choices(module, action: str, field: str) -> list[tuple[str, str]]:
    if field == "imagen":
        output = _query(module, module.runtime, "images", "--format", "{{.Repository}}\t{{.Tag}}\t{{.ID}}")
        references = []
        for line in output.splitlines():
            repository, tag, image_id = line.split("\t")
            references.append(f"{repository}:{tag}" if "<none>" not in (repository, tag) else image_id)
        return _values(references)
    output = _query(module, module.runtime, "ps", "--all", "--format", "{{.Names}}\t{{.State}}")
    options = []
    for line in output.splitlines():
        name, state = line.split("\t")
        if action == "stop" and state not in {"running", "restarting", "paused"}:
            continue
        if action == "start" and state == "running":
            continue
        options.append((f"{name} ({state})", name))
    return sorted(options, key=lambda entry: entry[1].casefold())


def _databases(module, engine: str) -> list[tuple[str, str]]:
    if engine == "postgres":
        output = _query(
            module, "psql", "-At", "-c",
            "SELECT datname FROM pg_database WHERE datallowconn AND NOT datistemplate",
            use_sudo=True, sudo_user="postgres",
        )
    elif engine in {"mysql", "mariadb"}:
        output = _query(module, "mysql", "--batch", "--skip-column-names", "-e", "SHOW DATABASES")
    elif engine == "mongodb":
        output = _query(module, "mongosh", "--quiet", "--eval", "db.adminCommand({listDatabases:1,nameOnly:true}).databases.forEach(d=>print(d.name))")
    else:
        return []
    return _values(output.splitlines())


def _block_devices(module) -> list[tuple[str, str]]:
    data = json.loads(_query(module, "lsblk", "--json", "--paths", "--output", "NAME,FSTYPE,SIZE"))

    def walk(devices):
        for device in devices:
            name, filesystem = device["name"], device.get("fstype")
            if filesystem and filesystem not in {"swap", "LVM2_member", "crypto_LUKS", "linux_raid_member"}:
                yield (f"{name} · {filesystem} · {device['size']}", name)
            yield from walk(device.get("children") or [])

    return list(walk(data["blockdevices"]))


def load_choices(module, action: str, field: str, engine: str = "") -> list[tuple[str, str]]:
    if field in MULTIPLE_CHOICES:
        return _values(service["unit"] for service in list_active_services())
    if module.name == "containers":
        return _container_choices(module, action, field)
    if module.name == "network":
        if field == "config":
            return _vpn_profiles(module)
        if field == "session":
            return _vpn_sessions(module)
        if field == "interface":
            output = json.loads(_query(module, "ip", "-json", "link", "show"))
            return _values(entry["ifname"] for entry in output)
        return _values(
            host for line in Path("/etc/hosts").read_text().splitlines()
            for host in line.partition("#")[0].split()[1:]
        )
    if module.name == "web_services":
        if field == "site":
            return module.site_choices(engine)
        options = []
        for record in module.installed_services():
            service = record["unit"].removesuffix(".service")
            if action.startswith("site_") or action == "proxy_create":
                if site_layout(service) is None:
                    continue
            if action == "config_check" and service not in {"nginx", "apache2", "httpd", "caddy"}:
                continue
            options.append((f"{record['unit']} · {record['active']}", service))
        return options
    if module.name in {"databases", "backups"}:
        if field == "engine":
            engines = ["postgres", "mysql", "mariadb"]
            if module.name == "databases" and action != "list_databases":
                engines.append("mongodb")
            return _values(engines)
        if field == "db":
            return _databases(module, engine)
        backup_dir = Path(module.backup_dir)
        if not backup_dir.exists():
            return []
        return [(path.name, str(path)) for path in sorted(backup_dir.iterdir())
                if path.is_file() and path.name.endswith((".tar.gz", ".tgz"))]
    if module.name == "storage":
        if field == "device":
            return _block_devices(module)
        filesystems = json.loads(_query(module, "findmnt", "--real", "--list", "--json", "--output", "TARGET,SOURCE"))["filesystems"]
        return [(f"{fs['target']} · {fs['source']}", fs["target"]) for fs in filesystems
                if fs["target"] != "/" and not fs["target"].startswith("/snap/")]
    if module.name == "users":
        if field == "shell":
            return _values(line.strip() for line in Path("/etc/shells").read_text().splitlines() if line.startswith("/"))
        output = _query(module, "getent", "passwd")
        return _values(line.split(":", 1)[0] for line in output.splitlines())
    if module.name == "virtualization":
        args = ["virsh", "list"]
        if action != "stop_vm":
            args.append("--all")
        return _values(_query(module, *args, "--name", use_sudo=action != "info_vm").splitlines())
    if module.name == "performance":
        return _values(
            line.split("=", 1)[0].strip()
            for line in _query(module, "sysctl", "-a", "-e").splitlines() if "=" in line
        )
    if module.name == "firewall":
        return _values(["tcp", "udp"])
    if field == "method":
        return _values(["GET", "HEAD", "OPTIONS", "POST", "PUT", "PATCH", "DELETE"])
    return [(endpoint.get("name") or endpoint["url"], endpoint["url"])
            for endpoint in module.module_config.get("endpoints", []) if endpoint.get("url")]
