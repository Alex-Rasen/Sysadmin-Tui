"""Diagnóstico de una interfaz y selección de reparaciones de alcance local."""
from hashlib import sha256
from ipaddress import ip_address
import json
import re
from dataclasses import dataclass


@dataclass(frozen=True)
class NetworkRepair:
    label: str
    command: tuple[str, ...]
    may_interrupt: bool = False


@dataclass(frozen=True)
class InterfaceReport:
    index: int
    checks: tuple[str, ...]
    repair: NetworkRepair | None

    def __str__(self) -> str:
        lines = self.checks
        if self.repair:
            lines += (f"Reparación disponible: {self.repair.label}.",)
        return "\n\n".join(lines)

    def revision(self) -> str:
        identity = (self.index, self.repair.command if self.repair else ())
        return sha256(repr(identity).encode()).hexdigest()


def _request(module, *args: str, timeout: int = 5) -> tuple[int, str, str]:
    return module.run_command(list(args), timeout=timeout)


def _json_rows(module, *args: str) -> list | None:
    code, out, _ = _request(module, *args)
    if code:
        return None
    rows = json.loads(out)
    return rows if isinstance(rows, list) else None


def _nm_profile(module, interface: str, available: str) -> tuple[str | None, bool]:
    code, out, _ = _request(
        module, "nmcli", "-t", "-e", "no", "-f", "UUID,DEVICE,FILENAME", "connection", "show", "--active",
    )
    if code == 0:
        for line in out.splitlines():
            uuid, _, device_and_file = line.partition(":")
            device, _, filename = device_and_file.partition(":")
            if device == interface and filename and _is_uuid(uuid):
                return uuid, False
    paths = {
        path for part in available.split(",") if
        re.fullmatch(r"/org/freedesktop/NetworkManager/Settings/[0-9]+", path := part.strip())
    }
    if len(paths) > 1:
        return None, True
    if paths:
        code, out, _ = _request(module, "nmcli", "-g", "connection.uuid", "connection", "show", "path", paths.pop())
        if code == 0 and _is_uuid(out.strip()):
            return out.strip(), False
    return None, False


def _is_uuid(value: str) -> bool:
    return bool(re.fullmatch(r"[\da-fA-F]{8}(?:-[\da-fA-F]{4}){3}-[\da-fA-F]{12}", value))


def _networkd_managed(module, interface: str) -> bool:
    code, _, _ = _request(module, "systemctl", "is-active", "--quiet", "systemd-networkd.service")
    if code:
        return False
    code, out, _ = _request(module, "networkctl", "--no-pager", "--no-legend", "list", interface)
    return code == 0 and any(
        len(parts := line.split()) >= 5 and parts[1] == interface
        and parts[-1] in {"configured", "configuring", "failed"}
        for line in out.splitlines()
    )


def _dns_servers(module, interface: str, nm_managed: bool) -> list[str] | None:
    code, out, _ = _request(module, "resolvectl", "dns", interface)
    values = out.partition(":")[2].split() if code == 0 else None
    if not values and nm_managed:
        nm_code, nm_out, _ = _request(
            module, "nmcli", "-e", "no", "-g", "IP4.DNS,IP6.DNS", "device", "show", interface,
        )
        if nm_code == 0:
            return [server for server in re.split(r"[\s,]+", nm_out) if server and server != "--"]
    return values


def _dns_name(value: str) -> str:
    try:
        name = value.rstrip(".").encode("idna").decode("ascii")
    except UnicodeError:
        raise ValueError("Indica un dominio DNS válido.") from None
    if not name or len(name) > 253 or not all(
        re.fullmatch(r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?", label)
        for label in name.split(".")
    ):
        raise ValueError("Indica un dominio DNS válido.")
    return name + "."


def diagnose(module, interface: str, domain: str = "", *, probe: bool = True) -> InterfaceReport:
    if not interface or interface.startswith("-") or not re.fullmatch(r"[^\s/\x00]+", interface):
        raise ValueError("Selecciona una interfaz válida.")
    domain = _dns_name(domain) if domain else ""
    devices = _json_rows(module, "ip", "-j", "-details", "address", "show", "dev", interface)
    if not devices:
        raise RuntimeError(f"No se pudo consultar {interface}. Comprueba si la interfaz sigue disponible.")
    device = devices[0]
    flags = set(device.get("flags", []))
    state = device.get("operstate", "UNKNOWN")
    up = "UP" in flags
    no_carrier = up and (
        "NO-CARRIER" in flags or (state in {"DOWN", "LOWERLAYERDOWN"} and "LOWER_UP" not in flags)
    )
    loopback = "LOOPBACK" in flags
    member = device.get("master")
    ipv4 = []
    ipv6 = []
    for address in device.get("addr_info", []):
        if address.get("scope") != "global" or address.get("tentative") or address.get("dadfailed"):
            continue
        if ip_address(address["local"]).is_link_local:
            continue
        entry = f"{address['local']}/{address['prefixlen']}"
        if address.get("family") == "inet":
            ipv4.append(entry)
        elif address.get("family") == "inet6":
            ipv6.append(entry)

    checks = [f"Interfaz: {interface} · estado operativo: {state}"]
    if not up:
        checks.append("Problema: la interfaz está desactivada administrativamente.")
    elif no_carrier:
        checks.append("Problema: no hay enlace. Revisa el cable, la asociación Wi-Fi o el enlace subyacente.")
    else:
        checks.append("Interfaz habilitada.")

    if loopback or member:
        detail = f"Comprueba el direccionamiento en {member}." if member else "Es la interfaz de loopback."
        checks.append(f"Nota: {detail}")
        return InterfaceReport(device["ifindex"], tuple(checks), None)

    code, nm_out, _ = _request(
        module, "nmcli", "-e", "no", "-g",
        "GENERAL.STATE,GENERAL.TYPE,CONNECTIONS.AVAILABLE-CONNECTION-PATHS",
        "device", "show", interface,
    )
    nm_fields = nm_out.splitlines() if code == 0 else []
    nm_state = nm_fields[0].partition(" ")[0] if nm_fields else ""
    nm_managed = nm_state.isdecimal() and int(nm_state) >= 20 and "externally" not in nm_fields[0]
    wifi = len(nm_fields) > 1 and nm_fields[1] == "wifi"
    checks.append(f"IPv4 global: {', '.join(ipv4) or 'sin dirección'}\nIPv6 global: {', '.join(ipv6) or 'sin dirección'}")
    needs_address = up and not no_carrier and not (ipv4 or ipv6)
    if needs_address:
        checks.append("Problema: falta una dirección IP global utilizable. Si la interfaz es sólo de enlace, puede ser normal.")
    elif up and not no_carrier:
        checks.append("No se detectaron problemas de enlace ni de direccionamiento.")

    routes = []
    for family in ("-4", "-6"):
        rows = _json_rows(module, "ip", "-j", family, "route", "show", "table", "all", "default", "dev", interface)
        if rows is None:
            checks.append(f"No se pudo consultar la ruta IPv{family[-1]} de esta interfaz.")
            continue
        for route in rows:
            if route.get("dst") == "default":
                routes.append((family, route.get("gateway"), route.get("metric", 0)))
    if routes:
        checks.append("Rutas por defecto:\n" + "\n".join(
            f"IPv{family[-1]}: {gateway or 'directa'}" for family, gateway, _ in routes
        ))
    else:
        checks.append("No se observó una ruta por defecto en esta interfaz. Una interfaz local puede funcionar sin ella.")

    if probe and up and not no_carrier and routes:
        for family, gateway, _ in sorted(routes, key=lambda route: route[2]):
            if not gateway or (family == "-4" and not ipv4) or (family == "-6" and not ipv6):
                continue
            status, _, _ = _request(module, "ping", family, "-I", interface, "-c", "1", "-W", "2", gateway, timeout=4)
            detail = {0: "responde", 1: "sin respuesta ICMP; el equipo puede filtrar ping"}.get(
                status, "no se pudo comprobar",
            )
            checks.append(f"Gateway {gateway}: {detail}.")
            break

    servers = _dns_servers(module, interface, nm_managed)
    if servers:
        checks.append(f"DNS de la interfaz: {', '.join(servers)}.")
    elif servers is not None:
        checks.append("No hay DNS asignado a este enlace. El equipo puede estar usando un resolver global.")
    else:
        checks.append("No se pudo consultar la configuración DNS específica de este enlace.")
    if domain and probe and up and not no_carrier and (ipv4 or ipv6):
        code, out, err = _request(
            module, "resolvectl", f"--interface={interface}", "--protocol=dns", "query", "--", domain,
            timeout=8,
        )
        if code == 0:
            checks.append(f"Resolución DNS por esta interfaz:\n{out.strip()}")
        else:
            checks.append(f"Resolución DNS no confirmada para {domain} {((err or out).strip())}")

    repair = None
    if not up or needs_address or (no_carrier and nm_managed and wifi):
        if nm_managed:
            uuid, ambiguous = _nm_profile(module, interface, nm_fields[2] if len(nm_fields) > 2 else "")
            if uuid:
                repair = NetworkRepair(
                    "Reactivar el perfil existente",
                    ("nmcli", "--wait", "25", "connection", "up", "uuid", uuid, "ifname", interface),
                    may_interrupt=True,
                )
            else:
                checks.append("Hay varios perfiles disponibles. Elige el perfil correcto en NetworkManager."
                              if ambiguous else "No se encontró un perfil de NetworkManager para reactivar.")
        elif _networkd_managed(module, interface):
            repair = NetworkRepair(
                "Reaplicar la configuración de systemd-networkd",
                ("networkctl", "reconfigure", interface), may_interrupt=True,
            )
        elif not up:
            repair = NetworkRepair("Habilitar la interfaz", ("ip", "link", "set", "dev", interface, "up"))

    return InterfaceReport(device["ifindex"], tuple(checks), repair)
