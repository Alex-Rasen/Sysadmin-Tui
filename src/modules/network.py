"""
Modulo de gestion de red.
"""
import shlex

from src.modules.base import BaseModule, ModuleRegistry
from src.modules.form_choices import VPN_CONFIG_PREFIX, vpn_profiles
from src.utils.system import get_ip_addresses, get_routes, get_dns_servers, list_interfaces


class Module(BaseModule):
    display_name = "Redes"
    name = "network"
    actions = {
        "info": {"description": "Informacion de red general", "params": {}},
        "interfaces": {"description": "Listar interfaces", "params": {}},
        "routes": {"description": "Mostrar tabla de rutas", "params": {}},
        "dns": {"description": "Mostrar servidores DNS", "params": {}},
        "edit_hosts": {"description": "Mostrar /etc/hosts", "params": {}},
        "ping": {"description": "Hacer ping a un host", "params": {"host": "str"}},
        "traceroute": {"description": "Trazar ruta a un host", "params": {"host": "str"}},
        "interface_info": {"description": "Mostrar informacion detallada de una interfaz", "params": {"interface": "str"}},
        "interface_up": {"description": "Activar un dispositivo de red", "params": {"interface": "str"}},
        "interface_down": {"description": "Desactivar un dispositivo de red", "params": {"interface": "str"}},
        "set_static_ip": {
            "description": "Configurar IP estatica con NetworkManager",
            "params": {"interface": "str", "address": "str", "gateway": "str?", "dns": "str?"},
        },
        "set_dhcp": {"description": "Configurar DHCP en un dispositivo con NetworkManager", "params": {"interface": "str"}},
        "set_dns": {"description": "Configurar DNS en un dispositivo con NetworkManager", "params": {"interface": "str", "dns": "str"}},
        "vpn_status": {"description": "Mostrar sesiones y configuraciones OpenVPN3", "params": {}},
        "vpn_configs": {"description": "Listar configuraciones OpenVPN3 importadas", "params": {}},
        "vpn_sessions": {"description": "Listar sesiones OpenVPN3 activas", "params": {}},
        "vpn_import": {
            "description": "Importar configuracion OpenVPN3",
            "params": {"config_path": "str", "name": "str?", "persistent": "bool?"},
        },
        "vpn_connect": {"description": "Conectarse a una VPN OpenVPN3", "params": {"config": "str"}},
        "vpn_disconnect": {
            "description": "Desconectarse de una sesion VPN OpenVPN3",
            "params": {"session": "str?", "config": "str?"},
        },
        "vpn_remove": {"description": "Eliminar una configuracion OpenVPN3", "params": {"config": "str"}},
    }

    def _format_result(self, code: int, out: str, err: str, success_message: str = "") -> str:
        if code == 0:
            return out.strip() or success_message
        return f"Error ({code}): {(err or out).strip()}"

    def _q(self, value) -> str:
        return shlex.quote(str(value))

    def _nm_connection_for_interface(self, interface: str) -> str:
        code, out, err = self.run_command(f"nmcli -g GENERAL.CONNECTION device show {self._q(interface)}")
        if code != 0:
            raise RuntimeError((err or out).strip() or f"No se pudo consultar la interfaz {interface}")
        connection = out.strip()
        if not connection or connection == "--":
            raise RuntimeError(f"La interfaz {interface} no tiene conexion activa en NetworkManager")
        return connection

    def _bool_param(self, value, default: bool = False) -> bool:
        if value is None:
            return default
        if isinstance(value, bool):
            return value
        return str(value).strip().lower() in {"1", "true", "yes", "si", "s", "on"}

    def render_summary(self) -> str:
        ips = get_ip_addresses()
        return f"IPs del sistema:\n" + "\n".join(ips) if ips else "Sin IPs detectadas"

    def action_info(self) -> str:
        return self.render_summary() + "\n\n" + self.action_routes() + "\n\nDNS:\n" + self.action_dns()

    def action_interfaces(self) -> str:
        return list_interfaces()

    def action_routes(self) -> str:
        return get_routes()

    def action_dns(self) -> str:
        return get_dns_servers()

    def action_edit_hosts(self) -> str:
        with open("/etc/hosts", "r") as f:
            return f.read()

    def action_ping(self, host) -> str:
        code, out, err = self.run_command(f"ping -c 4 {self._q(host)}")
        return out if code == 0 else f"Error: {err}"

    def action_traceroute(self, host) -> str:
        code, out, err = self.run_command(f"traceroute {self._q(host)}")
        return out if code == 0 else f"Error: {err}"

    def action_interface_info(self, interface) -> str:
        code, out, err = self.run_command(f"ip -details address show dev {self._q(interface)}")
        return self._format_result(code, out, err)

    def action_interface_up(self, interface) -> str:
        code, out, err = self.run_command(f"nmcli device connect {self._q(interface)}", use_sudo=True)
        return self._format_result(code, out, err, f"Interfaz {interface} activada")

    def action_interface_down(self, interface) -> str:
        code, out, err = self.run_command(f"nmcli device disconnect {self._q(interface)}", use_sudo=True)
        return self._format_result(code, out, err, f"Interfaz {interface} desactivada")

    def action_set_static_ip(self, interface, address, gateway="", dns="") -> str:
        connection = self._nm_connection_for_interface(interface)
        commands = [
            f"nmcli connection modify {self._q(connection)} ipv4.method manual ipv4.addresses {self._q(address)}",
        ]
        if gateway:
            commands.append(f"nmcli connection modify {self._q(connection)} ipv4.gateway {self._q(gateway)}")
        if dns:
            commands.append(f"nmcli connection modify {self._q(connection)} ipv4.dns {self._q(dns)}")
        commands.append(f"nmcli connection up {self._q(connection)}")
        code, out, err = self.run_command(" && ".join(commands), use_sudo=True)
        return self._format_result(code, out, err, f"IP estatica aplicada en {interface}")

    def action_set_dhcp(self, interface) -> str:
        connection = self._nm_connection_for_interface(interface)
        command = (
            f"nmcli connection modify {self._q(connection)} ipv4.method auto "
            "ipv4.addresses '' ipv4.gateway '' ipv4.dns '' && "
            f"nmcli connection up {self._q(connection)}"
        )
        code, out, err = self.run_command(command, use_sudo=True)
        return self._format_result(code, out, err, f"DHCP aplicado en {interface}")

    def action_set_dns(self, interface, dns) -> str:
        connection = self._nm_connection_for_interface(interface)
        command = f"nmcli connection modify {self._q(connection)} ipv4.dns {self._q(dns)} && nmcli connection up {self._q(connection)}"
        code, out, err = self.run_command(command, use_sudo=True)
        return self._format_result(code, out, err, f"DNS aplicado en {interface}")

    def action_vpn_status(self) -> str:
        return f"Configuraciones:\n{self.action_vpn_configs()}\n\nSesiones:\n{self.action_vpn_sessions()}"

    def action_vpn_configs(self) -> str:
        code, out, err = self.run_command("openvpn3 configs-list")
        return self._format_result(code, out, err)

    def action_vpn_sessions(self) -> str:
        code, out, err = self.run_command("openvpn3 sessions-list")
        return self._format_result(code, out, err)

    def action_vpn_import(self, config_path, name="", persistent="true") -> str:
        command = f"openvpn3 config-import --config {self._q(config_path)}"
        if name:
            command += f" --name {self._q(name)}"
        if self._bool_param(persistent, default=True):
            command += " --persistent"
        code, out, err = self.run_command(command)
        return self._format_result(code, out, err, "Configuracion VPN importada")

    def action_vpn_connect(self, config, *, interactive=False) -> str:
        if config.startswith(VPN_CONFIG_PREFIX):
            profiles = vpn_profiles(self)
            name = next((name for name, path in profiles if path == config), None)
            if not name:
                raise ValueError("El perfil seleccionado ya no está disponible. Vuelve a abrir la lista.")
            if sum(profile_name == name for profile_name, _ in profiles) > 1:
                raise ValueError(f"Hay varios perfiles llamados {name}. Asígnales nombres únicos en OpenVPN 3.")
            config = name
        if interactive:
            command = ["openvpn3", "session-start", f"--config={config}"]
            code, out, err = self.run_command(command, interactive=True)
        else:
            code, out, err = self.run_command(f"openvpn3 session-start --config {self._q(config)}")
        if interactive and code != 0 and not (out or err):
            err = "OpenVPN 3 no pudo conectar. El detalle quedó en la terminal."
        return self._format_result(code, out, err, f"Conexion VPN iniciada: {config}")

    def action_vpn_disconnect(self, session="", config="") -> str:
        if not session and not config:
            raise ValueError("Indica --session <ruta_sesion> o --config <nombre_configuracion>")
        target = f"--session-path {self._q(session)}" if session else f"--config {self._q(config)}"
        code, out, err = self.run_command(f"openvpn3 session-manage --disconnect {target}")
        return self._format_result(code, out, err, "Sesion VPN desconectada")

    def action_vpn_remove(self, config) -> str:
        option = "--config-path" if config.startswith(VPN_CONFIG_PREFIX) else "--config"
        code, out, err = self.run_command(f"openvpn3 config-remove {option} {self._q(config)} --force")
        return self._format_result(code, out, err, f"Configuracion VPN eliminada: {config}")


ModuleRegistry.register(Module)
