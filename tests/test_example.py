def test_import_modules():
    import src.modules
    from src.modules.base import ModuleRegistry
    modules = ModuleRegistry.get_all()
    assert len(modules) >= 15
    assert next(iter(modules)) == "performance"

def test_config_load():
    from src.config import AppConfig
    config = AppConfig.load(None)
    assert config.theme == "dark"

def test_performance_process_rows_shape():
    from src.config import AppConfig
    from src.executor import CommandExecutor
    from src.logger import AuditLogger
    from src.modules.performance import Module

    config = AppConfig.load(None)
    module = Module(config, CommandExecutor(config), AuditLogger(config.audit_log))
    processes = module.list_processes(limit=5)

    assert processes
    assert {"pid", "cpu_percent", "ram_bytes", "disk_bytes", "net_connections", "command"} <= set(processes[0])


class FakePerformanceExecutor:
    def __init__(self):
        self.commands = []

    def run(self, command, use_sudo=False):
        self.commands.append((command, use_sudo))
        if command.startswith("systemctl list-units"):
            return (
                0,
                "\n".join(
                    [
                        "bluetooth.service loaded active running Bluetooth service",
                        "docker.service loaded active running Docker",
                        "NetworkManager.service loaded active running Network Manager",
                        "dbus.service loaded active running D-Bus",
                    ]
                ),
                "",
            )
        return 0, "", ""


def make_performance_module():
    from src.modules.performance import Module

    executor = FakePerformanceExecutor()
    return Module(FakeConfig(), executor, FakeLogger()), executor


def test_gaming_turbo_plan_keeps_protected_services():
    module, _executor = make_performance_module()

    plan = module.action_gaming_turbo_plan(extra_services="NetworkManager,redis-server", keep_services="docker")

    assert "bluetooth.service" in plan
    assert "docker.service" not in plan
    assert "NetworkManager.service" not in plan


def test_gaming_turbo_on_stops_only_selected_services():
    module, executor = make_performance_module()
    module._save_turbo_state = lambda services: None

    result = module.action_gaming_turbo_on()

    assert "bluetooth.service" in result
    assert "docker.service" in result
    assert ("systemctl stop bluetooth.service", True) in executor.commands
    assert ("systemctl stop docker.service", True) in executor.commands
    assert ("systemctl stop NetworkManager.service", True) not in executor.commands


class FakeConfig:
    audit_log = "/tmp/sysadmin-tui-test.log"

    def get_module_config(self, _name):
        return {}


class FakeLogger:
    def log(self, *_args, **_kwargs):
        pass


class FakeExecutor:
    def __init__(self):
        self.commands = []

    def run(self, command, use_sudo=False):
        self.commands.append((command, use_sudo))
        if command.startswith("nmcli -g GENERAL.CONNECTION"):
            return 0, "Wired connection 1\n", ""
        return 0, "", ""


def make_network_module():
    from src.modules.network import Module

    executor = FakeExecutor()
    return Module(FakeConfig(), executor, FakeLogger()), executor


def test_network_vpn_actions_quote_paths_and_configs():
    module, executor = make_network_module()

    assert module.action_vpn_import("/tmp/client profile.ovpn", name="office vpn")
    assert module.action_vpn_connect("office vpn")
    assert module.action_vpn_disconnect(config="office vpn")

    assert executor.commands[0] == (
        "openvpn3 config-import --config '/tmp/client profile.ovpn' --name 'office vpn' --persistent",
        False,
    )
    assert executor.commands[1] == ("openvpn3 session-start --config 'office vpn'", False)
    assert executor.commands[2] == ("openvpn3 session-manage --disconnect --config 'office vpn'", False)


def test_network_static_ip_uses_nmcli_connection_for_device():
    module, executor = make_network_module()

    result = module.action_set_static_ip("eth0", "192.0.2.10/24", "192.0.2.1", "1.1.1.1,8.8.8.8")

    assert result == "IP estatica aplicada en eth0"
    assert executor.commands[0] == ("nmcli -g GENERAL.CONNECTION device show eth0", False)
    command, use_sudo = executor.commands[1]
    assert use_sudo is True
    assert "nmcli connection modify 'Wired connection 1' ipv4.method manual" in command
    assert "ipv4.addresses 192.0.2.10/24" in command
    assert "ipv4.gateway 192.0.2.1" in command
    assert "ipv4.dns 1.1.1.1,8.8.8.8" in command


def test_network_proxy_set_uses_gsettings_variants():
    module, executor = make_network_module()

    assert module.action_proxy_set(http="http://proxy.local:8080", no_proxy="localhost,127.0.0.1")

    command, use_sudo = executor.commands[0]
    assert use_sudo is False
    assert "gsettings set org.gnome.system.proxy mode 'manual'" in command
    assert "gsettings set org.gnome.system.proxy.http host" in command
    assert "proxy.local" in command
    assert "gsettings set org.gnome.system.proxy.http port 8080" in command
    assert "gsettings set org.gnome.system.proxy ignore-hosts" in command
