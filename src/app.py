"""
Aplicacion principal Textual que integra todos los modulos.
Proporciona una interfaz interactiva completa:
- Lista de modulos
- Lista de acciones del modulo seleccionado
- Formulario dinamico para parametros de la accion
- Ejecucion y muestra de resultados
"""
import asyncio
import re
from contextlib import ExitStack
from threading import get_ident
from typing import Optional, Dict, Any, List
from rich.markup import escape
from rich.text import Text
from textual import work
from textual.timer import Timer
from textual.app import App, ComposeResult, SuspendNotSupported
from textual.containers import Horizontal, ItemGrid, Vertical, ScrollableContainer
from textual.widgets import Header, Footer, Static, ListView, ListItem, Label, Input, Button, DataTable, Select, ProgressBar, SelectionList, TextArea
from textual.binding import Binding
from textual.message import Message

# Importar modulo para registrar todos los modulos
import src.modules  # noqa: F401
from src.config import AppConfig
from src.logger import AuditLogger
from src.executor import CommandExecutor
from src.modules.base import ModuleRegistry, BaseModule
from src.modules.form_choices import (
    EDITABLE_CHOICES, MULTIPLE_CHOICES, PATH_FIELDS, choice_label, load_choices,
)
from src.ui.screens import ConfirmSiteDeletion, NetworkDiagnosticScreen, PackageOperationScreen, PathPicker
from src.utils.system import list_active_services


class ContainerImageActionCompleted(Message):
    def __init__(self, button: Button, result: str, *, success: bool) -> None:
        super().__init__()
        self.button = button
        self.result = result
        self.success = success


class ImagePullProgress(Message):
    def __init__(self, percent: int) -> None:
        super().__init__()
        self.percent = percent


class SysAdminApp(App):
    """Aplicacion TUI principal."""

    TITLE = "SysAdmin TUI"
    SUB_TITLE = "Panel de administracion de servidores Linux"
    CSS = """
    Screen {
        background: #0b1118;
        color: #e7eef7;
    }
    Header, Footer {
        background: #0e1721;
        color: #91a3b7;
    }
    #sidebar {
        width: 25%;
        max-width: 30;
        background: #0d1721;
        border-right: solid #26384a;
        height: 100%;
        padding: 1 0;
    }
    #content {
        width: 75%;
        height: 100%;
        padding: 1 2;
        background: #0b1118;
    }
    #module_list {
        height: 100%;
    }
    #services_table {
        height: 14;
        margin-bottom: 1;
    }
    #services_table.container-services {
        height: 6;
    }
    #web_services_table {
        height: 9;
        margin-bottom: 1;
    }
    #input_configuracion {
        height: 13;
    }
    #image_pull_status {
        height: auto;
        padding: 0 1;
    }
    #image_pull_progress {
        width: 100%;
    }
    #image_pull_progress Bar {
        width: 1fr;
    }
    #container_images_table {
        height: 10;
        margin-bottom: 1;
    }
    #result_table {
        height: 1fr;
        margin-bottom: 1;
    }
    #process_table {
        height: 50vh;
        min-height: 5;
        margin-bottom: 1;
    }
    #process_actions {
        height: auto;
        margin-bottom: 1;
    }
    .section-title {
        text-style: bold;
        margin-top: 1;
        margin-bottom: 1;
    }
    .action-grid {
        height: auto;
        margin-bottom: 1;
        width: 100%;
        grid-gutter: 1;
    }
    .action-grid Button {
        width: 100%;
        text-wrap: wrap;
        text-overflow: fold;
    }
    #content_scroll Button {
        min-width: 0;
        max-width: 100%;
    }
    .status-panel {
        border: round #26384a;
        background: #111b26;
        padding: 1;
        margin-bottom: 1;
    }
    .sidebar-title {
        text-align: center;
        text-style: bold;
        padding: 1;
        background: #123b60;
        color: #e7eef7;
    }
    .content-title {
        text-align: center;
        text-style: bold;
        margin-bottom: 1;
    }
    .form-container {
        background: #111b26;
        border: round #26384a;
        padding: 1;
    }
    .form-field {
        margin-bottom: 1;
    }
    .form-container SelectionList {
        height: auto;
        max-height: 8;
    }
    Button {
        padding: 0 1;
    }
    ListItem {
        color: #a9b8c8;
        padding: 0 1;
    }
    ListItem.--highlight {
        background: #123b60;
        color: #ffffff;
    }
    DataTable {
        background: #111b26;
        border: round #26384a;
    }
    .content-title {
        color: #e7eef7;
        background: #111b26;
        border-bottom: solid #26384a;
        padding: 1;
    }
    """

    BINDINGS = [
        Binding("ctrl+q", "quit", "Salir"),
        Binding("f1", "show_help", "Ayuda"),
        Binding("escape", "go_back", "Atrás"),
        Binding("ctrl+s", "execute_action", "Ejecutar"),
    ]

    def __init__(self, config_path=None, confirm_destructive=True):
        super().__init__()
        self.config = AppConfig.load(config_path)
        self.confirm_destructive = confirm_destructive
        self.logger = AuditLogger(self.config.audit_log)
        self.executor = CommandExecutor(self.config)
        self.executor.terminal_runner = self._run_in_terminal
        self.registry = ModuleRegistry()
        self.current_module: Optional[BaseModule] = None
        self.current_action: Optional[str] = None
        self.action_params: Dict[str, Any] = {}
        self.action_inputs: Dict[str, Input | Select | SelectionList | TextArea] = {}
        self.web_site_revision = ""
        self.selected_service: Optional[str] = None
        self.selected_process_pid: Optional[int] = None
        self.process_sort_by: str = "cpu"
        self.process_sort_descending = True
        self.performance_refresh_timer: Optional[Timer] = None
        self.image_pull_active = False
        self.quit_after_image_pull = False
        self.state: str = "modules"  # "modules", "dashboard", "form", "result"

    SERVICE_KEYWORDS = {
        "containers": ["docker", "containerd", "podman", "crio"],
        "web_services": ["nginx", "apache", "httpd", "caddy", "php-fpm"],
        "firewall": ["ufw", "firewalld", "nftables", "iptables"],
        "network": ["network", "resolved", "dns", "ssh", "systemd-networkd"],
        "databases": ["postgres", "mysql", "mariadb", "mongo", "redis"],
        "api_microservices": ["api", "gunicorn", "uvicorn", "node", "pm2"],
        "storage": ["udisks", "lvm", "smart", "nfs", "smb", "mount"],
        "monitoring": ["prometheus", "grafana", "node-exporter", "telegraf", "zabbix"],
        "automation": ["cron", "atd", "timer"],
        "users": ["sssd", "nslcd", "ldap", "ssh"],
        "updates": ["apt", "dnf", "yum", "packagekit", "unattended"],
        "backups": ["backup", "borg", "restic", "rsync", "duplicity"],
        "performance": ["tuned", "irqbalance", "sysstat"],
        "virtualization": ["libvirtd", "virt", "qemu", "kvm"],
        "audit": ["auditd", "journald", "rsyslog", "syslog"],
    }

    def compose(self) -> ComposeResult:
        yield Header()
        with Vertical(id="image_pull_status") as status:
            status.display = False
            yield Static("", id="image_pull_label", markup=False)
            yield ProgressBar(show_eta=False, id="image_pull_progress")
        with Horizontal():
            with Vertical(id="sidebar"):
                yield Static("MODULOS", classes="sidebar-title")
                yield ListView(id="module_list")
            with Vertical(id="content"):
                yield ScrollableContainer(id="content_scroll")
        yield Footer()

    async def on_mount(self) -> None:
        self._terminal_thread = get_ident()
        self.query_one("#module_list", ListView).focus()
        self._populate_module_list()
        self.performance_refresh_timer = self.set_interval(2.0, self._refresh_process_table)
        await self._show_initial_module()

    def _run_in_terminal(self, command):
        if get_ident() != self._terminal_thread:
            return self.call_from_thread(self._run_in_terminal, command)
        failure = None
        with ExitStack() as stack:
            try:
                stack.enter_context(self.suspend())
            except SuspendNotSupported:
                pass
            try:
                result = command()
            except (Exception, KeyboardInterrupt) as error:
                failure = error
        if failure is not None:
            raise failure
        return result

    def _populate_module_list(self) -> None:
        """Llena la lista de modulos en la barra lateral."""
        list_view = self.query_one("#module_list", ListView)
        list_view.clear()
        for mod_name, mod_class in self.registry.get_all().items():
            list_view.append(ListItem(Label(mod_class.display_name)))

    async def _show_initial_module(self) -> None:
        mod_names = list(self.registry.get_all().keys())
        if not mod_names:
            return
        index = mod_names.index("performance") if "performance" in mod_names else 0
        self.query_one("#module_list", ListView).index = index
        await self._show_module_by_index(index)

    async def _show_module_by_index(self, index: int) -> None:
        mod_names = list(self.registry.get_all().keys())
        if index >= len(mod_names):
            return
        mod_name = mod_names[index]
        mod_class = self.registry.get_all()[mod_name]
        self.current_module = mod_class(self.config, self.executor, self.logger)
        self.selected_service = None
        self.selected_process_pid = None
        self.state = "dashboard"
        await self._populate_module_dashboard()

    def _compact_button(self, label: str, *, id: str, variant: str = "default") -> Button:
        return Button(label, id=id, variant=variant, compact=True)

    async def _populate_module_dashboard(self) -> None:
        """Muestra una vista GUI con servicios activos y botones de accion."""
        content = self.query_one("#content_scroll", ScrollableContainer)
        await content.remove_children()
        if not self.current_module:
            return
        await content.mount(Static(f"Modulo: {self.current_module.display_name}", classes="content-title"))
        if self.current_module.name == "performance":
            await self._mount_performance_dashboard(content)
            return
        if self.current_module.name == "web_services":
            await self._mount_web_dashboard(content)
            return
        await content.mount(Static("Servicios activos", classes="section-title"))
        table = DataTable(
            id="services_table",
            classes="container-services" if self.current_module.name == "containers" else None,
        )
        table.cursor_type = "row"
        table.add_columns("Servicio", "Estado", "Detalle")
        services = self._services_for_current_module()
        if services:
            for service in services:
                table.add_row(
                    service["unit"],
                    service["sub"],
                    service["description"] or "-",
                    key=service["unit"],
                )
        else:
            table.add_row("Sin servicios activos detectados", "-", "No hay unidades systemd relevantes")
        await content.mount(table)

        if self.current_module.name == "containers":
            await self._mount_container_images(content)

        await content.mount(Static("Acciones", classes="section-title"))
        actions = ItemGrid(classes="action-grid", min_column_width=24)
        await content.mount(actions)
        for action_name, action_def in self.current_module.actions.items():
            if not action_def.get("show_in_dashboard", True):
                continue
            desc = action_def.get("description", action_name)
            await actions.mount(self._compact_button(desc, id=f"action_{action_name}"))
        await actions.mount(self._compact_button("Detalle del servicio seleccionado", id="btn_service_detail", variant="primary"))
        table.focus()

    async def _mount_web_dashboard(self, content: ScrollableContainer) -> None:
        module = self.current_module
        await content.mount(Static("Servicios web instalados", classes="section-title"))
        table = DataTable(id="web_services_table")
        table.cursor_type = "row"
        table.add_columns("Servicio", "Estado", "Arranque", "Descripción")
        try:
            services = await asyncio.to_thread(module.installed_services)
        except (OSError, RuntimeError) as error:
            await content.mount(Static(str(error), classes="status-panel", markup=False))
            services = []
        for service in services:
            table.add_row(
                service["unit"], f"{service['active']} · {service['sub']}",
                service["enabled"], service["description"], key=service["unit"],
            )
        await content.mount(table)
        if services:
            if self.selected_service in table.rows:
                table.move_cursor(row=table.get_row_index(self.selected_service))
            controls = ItemGrid(
                self._compact_button("Iniciar", id="web_start"),
                self._compact_button("Detener", id="web_stop"),
                self._compact_button("Reiniciar", id="web_restart"),
                self._compact_button("Recargar", id="web_reload"),
                self._compact_button("Ver estado", id="web_status"),
                classes="action-grid", min_column_width=15,
            )
            await content.mount(controls)
            table.focus()
        else:
            await content.mount(Static("No se detectaron servicios web instalados."))
        await content.mount(Static("Configuración", classes="section-title"))
        await content.mount(ItemGrid(
            *(self._compact_button(action["description"], id=f"action_{name}")
              for name, action in module.actions.items() if action.get("show_in_dashboard", True)),
            classes="action-grid", min_column_width=24,
        ))

    def _web_service_at_cursor(self) -> str | None:
        table = self.query_one("#web_services_table", DataTable)
        return table.get_row_at(table.cursor_row)[0] if table.is_valid_row_index(table.cursor_row) else None

    async def _execute_web_service_control(self, action: str) -> None:
        service = self._web_service_at_cursor()
        if service is None:
            return
        self.selected_service = service
        try:
            result = self.current_module.execute_action(action, {"service": service})
        except (OSError, RuntimeError, ValueError) as error:
            await self._show_result(str(error), success=False, raw=True)
            return
        if action == "status":
            await self._show_result(result, raw=True)
        else:
            self.notify(result)
            await self._populate_module_dashboard()

    async def _mount_performance_dashboard(self, content: ScrollableContainer) -> None:
        await content.mount(Static("Visor de tareas", classes="section-title"))
        actions = ItemGrid(id="process_actions", classes="action-grid", min_column_width=16)
        await content.mount(actions)
        await actions.mount(self._compact_button("CPU", id="sort_cpu", variant="primary" if self.process_sort_by == "cpu" else "default"))
        await actions.mount(self._compact_button("RAM", id="sort_ram", variant="primary" if self.process_sort_by == "ram" else "default"))
        await actions.mount(self._compact_button("Disco", id="sort_disk", variant="primary" if self.process_sort_by == "disk" else "default"))
        await actions.mount(self._compact_button("Red", id="sort_net", variant="primary" if self.process_sort_by == "net" else "default"))
        await actions.mount(self._compact_button("Actualizar", id="btn_process_refresh"))
        await actions.mount(self._compact_button("Terminar proceso", id="btn_process_kill", variant="error"))

        table = DataTable(id="process_table")
        table.cursor_type = "row"
        for key, label in (
            ("pid", "PID"),
            ("user", "USER"),
            ("state", "S"),
            ("cpu", "CPU%"),
            ("ram_percent", "RAM%"),
            ("ram", "RAM"),
            ("disk", "DISCO"),
            ("net", "RED"),
            ("command", "COMANDO"),
        ):
            table.add_column(label, key=key)
        await content.mount(table)
        await self._refresh_process_table()
        table.focus()

        await content.mount(Static("Acciones", classes="section-title"))
        module_actions = ItemGrid(classes="action-grid", min_column_width=24)
        await content.mount(module_actions)
        for action_name, action_def in self.current_module.actions.items():
            if action_name in {"process_viewer", "terminate_process"}:
                continue
            desc = action_def.get("description", action_name)
            await module_actions.mount(self._compact_button(desc, id=f"action_{action_name}"))

    async def _refresh_process_table(self) -> None:
        if self.state != "dashboard" or not self.current_module or self.current_module.name != "performance":
            return
        try:
            table = self.query_one("#process_table", DataTable)
        except Exception:
            return
        cursor_pid = None
        if table.is_valid_row_index(table.cursor_row):
            cursor_pid = table.get_row_at(table.cursor_row)[0]
        scroll_x = table.scroll_x
        processes = self.current_module.list_processes(
            self.process_sort_by, descending=self.process_sort_descending
        )
        table.clear(columns=False)
        if str(self.selected_process_pid) not in {str(process["pid"]) for process in processes}:
            self.selected_process_pid = None
        if not processes:
            table.add_row("-", "-", "-", "-", "-", "-", "-", "-", "No se pudieron leer procesos")
            return
        for process in processes:
            table.add_row(
                str(process["pid"]),
                process["user"],
                process["state"],
                f"{process['cpu_percent']:.1f}",
                f"{process['ram_percent']:.1f}",
                self.current_module.format_bytes(process["ram_bytes"]),
                self.current_module.format_bytes(process["disk_bytes"]),
                str(process["net_connections"]),
                process["command"],
                key=str(process["pid"]),
            )
        if cursor_pid in table.rows:
            table.move_cursor(row=table.get_row_index(cursor_pid), scroll=False)
        if scroll_x:
            table.scroll_to(x=scroll_x, animate=False)

    async def _sort_process_table(self, sort_by: str, *, descending: bool) -> None:
        self.process_sort_by = sort_by
        self.process_sort_descending = descending
        for button in self.query("#process_actions Button"):
            if button.id in {"sort_cpu", "sort_ram", "sort_disk", "sort_net"}:
                button.variant = "primary" if button.id == f"sort_{sort_by}" and descending else "default"
        await self._refresh_process_table()

    async def on_data_table_header_selected(self, event: DataTable.HeaderSelected) -> None:
        sort_by = event.column_key.value
        if event.data_table.id == "process_table" and sort_by is not None:
            descending = sort_by == self.process_sort_by and not self.process_sort_descending
            await self._sort_process_table(sort_by, descending=descending)

    async def _mount_container_images(self, content: ScrollableContainer) -> None:
        """Muestra las imagenes disponibles del runtime de contenedores."""
        image_table = DataTable(id="container_images_table")
        image_table.cursor_type = "row"
        image_table.add_columns("Repositorio", "Etiqueta", "ID", "Tamaño")
        detail = Static("", id="container_images_detail", markup=False, classes="status-panel")
        await content.mount(
            Static("Imagenes disponibles (Enter para arrancar)", classes="section-title"),
            detail, image_table,
        )
        self._refresh_container_images(image_table, detail)

    def _refresh_container_images(self, image_table: DataTable, detail: Static) -> None:
        result = self.current_module.execute_action("images", {}) or ""
        image_table.clear()
        if not result.startswith("Error:"):
            for line in result.splitlines()[1:]:
                cells = self._split_columns(line)
                if len(cells) == 4:
                    image_table.add_row(*cells)
        detail.display = not image_table.row_count
        if detail.display:
            detail.update(result if result.startswith("Error:") else "Sin imágenes disponibles")

    async def _show_image_catalog(self) -> None:
        self.state = "image_catalog"
        content = self.query_one("#content_scroll", ScrollableContainer)
        await content.remove_children()
        catalog = Select([], prompt="Selecciona una imagen oficial", id="image_catalog")
        status = Static("", id="image_catalog_status", markup=False)
        buttons = ItemGrid(
            self._compact_button("Descargar", id="btn_pull_image", variant="primary"),
            self._compact_button("Actualizar catálogo", id="btn_refresh_image_catalog"),
            self._compact_button("Volver", id="btn_back"),
            classes="action-grid",
            min_column_width=20,
        )
        await content.mount(
            Static("Descargar Imagenes", classes="content-title"),
            status,
            catalog,
            Input(placeholder="Etiqueta (por defecto: latest)", id="image_tag"),
            buttons,
        )
        self._load_image_catalog()

    @work
    async def _load_image_catalog(self, refresh: bool = False) -> None:
        module = self.current_module
        catalog = self.query_one("#image_catalog", Select)
        status = self.query_one("#image_catalog_status", Static)
        refresh_button = self.query_one("#btn_refresh_image_catalog", Button)
        pull_button = self.query_one("#btn_pull_image", Button)
        catalog.disabled = refresh_button.disabled = pull_button.disabled = True
        status.update("Cargando catálogo…")
        names, message = await asyncio.to_thread(module.image_catalog, refresh)
        if catalog not in self.query(Select):
            return
        selected = catalog.value
        catalog.set_options((name, name) for name in names)
        if selected in names:
            catalog.value = selected
        status.update(message)
        refresh_button.disabled = False
        catalog.disabled = not names
        pull_button.disabled = catalog.disabled or self.image_pull_active
        if names:
            catalog.focus()

    @work(description="Ejecutar operación de imagen")
    async def _run_container_image_action(self, action: str, params: dict, button: Button) -> None:
        module = self.current_module
        button.disabled = True
        if action == "pull_image":
            params = {**params, "progress": lambda percent: self.post_message(ImagePullProgress(percent))}
        else:
            self.notify("Arrancando contenedor…")
        try:
            result = await asyncio.to_thread(module.execute_action, action, params)
        except (OSError, RuntimeError, ValueError) as error:
            self.post_message(ContainerImageActionCompleted(button, str(error), success=False))
        else:
            self.post_message(ContainerImageActionCompleted(button, result, success=True))

    def on_image_pull_progress(self, event: ImagePullProgress) -> None:
        if self.image_pull_active:
            self.query_one("#image_pull_progress", ProgressBar).update(total=100, progress=event.percent)

    async def on_container_image_action_completed(self, event: ContainerImageActionCompleted) -> None:
        pull = event.button.id == "btn_pull_image"
        event.button.disabled = False
        if pull:
            self.image_pull_active = False
            label = self.query_one("#image_pull_label", Static)
            bar = self.query_one("#image_pull_progress", ProgressBar)
            if event.success:
                label.update(event.result)
                bar.update(total=100, progress=100)
            else:
                label.update("La descarga de la imagen falló")
                bar.display = False
            for catalog in self.query("#image_catalog").results(Select):
                self.query_one("#btn_pull_image", Button).disabled = catalog.disabled
        if not event.success:
            self.notify(escape(event.result), severity="error", timeout=8)
        else:
            if not pull:
                self.notify(escape(event.result))
            if event.button in self.query(Button):
                await self._go_back()
            elif pull and self.state == "dashboard":
                for image_table in self.query("#container_images_table").results(DataTable):
                    self._refresh_container_images(image_table, self.query_one("#container_images_detail", Static))
        if pull and self.quit_after_image_pull:
            self.quit_after_image_pull = False
            if event.success:
                await super().action_quit()

    def _services_for_current_module(self) -> List[Dict[str, str]]:
        if not self.current_module:
            return []
        services = list_active_services()
        keywords = self.SERVICE_KEYWORDS.get(self.current_module.name, [])
        if not keywords:
            return services[:25]
        filtered = [
            service for service in services
            if any(keyword in f"{service['unit']} {service['description']}".lower() for keyword in keywords)
        ]
        return filtered[:25]

    async def _show_form(
        self, action_name: str, *, image: str = "",
        package_options: list[tuple[str, str]] | None = None,
    ) -> None:
        """Muestra selectores para elementos existentes y campos para datos nuevos."""
        module = self.current_module
        self.current_action = action_name
        action_def = module.actions[action_name]
        content = self.query_one("#content_scroll", ScrollableContainer)
        await content.remove_children()
        await content.mount(Static(f"Acción: {action_def['description']}", classes="content-title"))
        form = Vertical(classes="form-container")
        await content.mount(form)
        self.action_inputs = {}
        self.web_site_revision = ""
        initial_options = []
        for name, spec in action_def.get("params", {}).items():
            if module.name == "network" and action_name == "vpn_disconnect" and name == "config":
                continue  # La CLI conserva --config. La TUI selecciona la sesión inequívoca.
            optional = " [opcional]" if spec.endswith("?") and name != "session" else ""
            label = choice_label(module.name, action_name, name)
            editable_label = EDITABLE_CHOICES.get((module.name, name))
            await form.mount(Label(f"{label or name}{optional}"))
            if module.name == "web_services" and name == "configuracion":
                control = TextArea("", show_line_numbers=True, id="input_configuracion", disabled=True)
                self.action_inputs[name] = control
                await form.mount(control, Static("", id="site_editor_status", markup=False))
                continue
            if name == "paquete" and package_options is not None:
                control = Select(
                    [(Text(description), value) for description, value in package_options],
                    prompt="Selecciona un paquete", id="input_paquete",
                )
                self.action_inputs[name] = control
                await form.mount(control)
                control.focus()
                continue
            if label or spec.rstrip("?") == "bool":
                if name in MULTIPLE_CHOICES:
                    control = SelectionList(id=f"input_{name}")
                else:
                    options = [("Sí", "true"), ("No", "false")] if spec.rstrip("?") == "bool" else []
                    control = Select(options, prompt="Selecciona una opción", id=f"input_{name}")
                    if not options:
                        control.disabled = True
                self.action_inputs[name] = control
                await form.mount(control)
                if label:
                    notice = Static("", id=f"choice_status_{name}", markup=False)
                    await form.mount(notice)
                    selected = image if name == "imagen" else ""
                    if module.name == "web_services" and name == "service" and self.selected_service:
                        selected = self.selected_service.removesuffix(".service")
                    initial_options.append(self._load_form_choices(name, control, notice, selected=selected))
                continue

            placeholder = f"{name} ({spec.rstrip('?')})"
            if module.name == "web_services":
                placeholder = {
                    "dominio": "sitio.ejemplo.cl", "raiz": "/var/www/sitio",
                    "puerto": "80", "destino": "http://127.0.0.1:3000",
                }.get(name, placeholder)
            if action_name == "run_image":
                placeholder = {
                    "nombre": "mi-contenedor", "puertos": "8080:80 8443:443",
                    "volumenes": "datos:/data", "entorno": "CLAVE=valor", "comando": "sleep 60",
                }[name]
            control = Input(
                placeholder=placeholder, id=f"input_{name}",
                password=action_name == "run_image" and name == "entorno",
            )
            self.action_inputs[name] = control
            if editable_label:
                known = Select([], prompt=editable_label, id=f"known_{name}", disabled=True)
                notice = Static("", id=f"choice_status_{name}", markup=False)
                await form.mount(known, notice)
                initial_options.append(self._load_form_choices(name, known, notice))
            await form.mount(control)
            if (module.name, name) in PATH_FIELDS:
                directory = name in {"mountpoint", "raiz"}
                await form.mount(self._compact_button(
                    "Explorar carpetas" if directory else "Explorar archivos", id=f"pick_{name}",
                ))

        await form.mount(ItemGrid(
            self._compact_button(
                "Instalar" if package_options is not None else "Ejecutar",
                id="btn_execute", variant="primary",
            ),
            self._compact_button("Volver", id="btn_back"),
            classes="action-grid", min_column_width=15,
        ))
        await asyncio.gather(*initial_options)

    async def _load_form_choices(
        self, name: str, control: Select | SelectionList, notice: Static, *,
        selected: str = "", engine: str = "",
    ) -> None:
        control.disabled = True
        message = "No hay elementos disponibles."
        if name == "db" and not engine:
            options = []
            message = "Selecciona primero un motor."
        elif name == "site" and not engine:
            options = []
            message = "Selecciona primero un servicio web."
        else:
            try:
                options = await asyncio.to_thread(load_choices, self.current_module, self.current_action, name, engine)
            except (OSError, RuntimeError, ValueError, KeyError) as error:
                options = []
                message = f"No se pudo obtener la lista. {error}"
        if not control.is_attached:
            return
        if isinstance(control, SelectionList):
            control.clear_options()
            control.add_options((Text(label), value) for label, value in options)
        else:
            control.set_options((Text(label), value) for label, value in options)
            if selected and any(selected == value for _, value in options):
                control.value = selected
        control.disabled = not options
        notice.display = not options
        notice.update(message)

    async def on_select_changed(self, event: Select.Changed) -> None:
        if self.state != "form":
            return
        select_id = event.select.id or ""
        if select_id.startswith("known_") and not event.select.is_blank():
            name = select_id.removeprefix("known_")
            self.query_one(f"#input_{name}", Input).value = event.value
        if event.select is self.action_inputs.get("engine") and "db" in self.action_inputs:
            await self._load_form_choices(
                "db", self.action_inputs["db"], self.query_one("#choice_status_db", Static),
                engine="" if event.select.is_blank() else event.value,
            )
        if self.current_module and self.current_module.name == "web_services":
            if event.select is self.action_inputs.get("service") and "site" in self.action_inputs:
                await self._load_site_editor()
                await self._load_form_choices(
                    "site", self.action_inputs["site"], self.query_one("#choice_status_site", Static),
                    engine="" if event.select.is_blank() else event.value,
                )
            elif event.select is self.action_inputs.get("site"):
                await self._load_site_editor(load=True)

    async def _load_site_editor(self, *, load: bool = False) -> None:
        if self.current_action != "site_edit":
            return
        editor = self.query_one("#input_configuracion", TextArea)
        notice = self.query_one("#site_editor_status", Static)
        editor.disabled = True
        editor.load_text("")
        self.web_site_revision = ""
        notice.update("")
        service = self.query_one("#input_service", Select)
        site = self.query_one("#input_site", Select)
        if not load or service.is_blank() or site.is_blank():
            return
        try:
            content, self.web_site_revision = await asyncio.to_thread(
                self.current_module.read_site, service.value, site.value,
            )
        except (OSError, RuntimeError, ValueError) as error:
            notice.update(str(error))
            return
        editor.load_text(content)
        editor.disabled = False

    async def _execute_current_action(self) -> None:
        """Recopila y valida los elementos seleccionados antes de ejecutar."""
        if not self.current_module or not self.current_action:
            return
        params = {}
        spec = self.current_module.actions[self.current_action].get("params", {})
        for name, control in self.action_inputs.items():
            if isinstance(control, SelectionList):
                value = ",".join(control.selected)
            elif isinstance(control, Select):
                value = "" if control.is_blank() else control.value
            elif isinstance(control, TextArea):
                value = control.text if not control.disabled else ""
            else:
                value = control.value.strip()
            if value == "":
                if not spec[name].endswith("?") or name == "session":
                    label = choice_label(self.current_module.name, self.current_action, name) or name
                    self.notify(f"Completa el campo {label}.", severity="warning")
                    if not control.disabled:
                        control.focus()
                    return
                continue
            type_str = spec[name].rstrip("?")
            if type_str == "int":
                try:
                    value = int(value)
                except ValueError:
                    self.notify(f"El parámetro {name} debe ser entero.", severity="error")
                    return
            elif type_str == "bool":
                value = value == "true"
            params[name] = value
        if self.current_module.name == "containers" and self.current_action == "run_image":
            button = self.query_one("#btn_execute", Button)
            if not button.disabled:
                self._run_container_image_action("run_image", params, button)
            return
        if self.current_module.name == "packages":
            self.push_screen(
                PackageOperationScreen(self.current_module, self.current_action, params),
                self._show_package_results,
            )
            return
        if self.current_module.name == "network" and self.current_action == "diagnose_interface":
            self.push_screen(NetworkDiagnosticScreen(
                self.current_module, params["interface"], params.get("dominio", ""),
            ))
            return
        if self.current_module.name == "web_services":
            if self.current_action == "site_edit":
                params["revision"] = self.web_site_revision
            elif self.current_action == "site_delete" and self.confirm_destructive:
                self.push_screen(ConfirmSiteDeletion(params["site"]), self._delete_selected_site(params))
                return
        try:
            if self.current_module.name == "network" and self.current_action == "vpn_connect":
                params["interactive"] = True
            result = self.current_module.execute_action(self.current_action, params) or ""
            success = not result.startswith(("Error:", "Error ("))
            raw = not success or self.current_action.startswith("logs") or self.current_module.name == "web_services"
            await self._show_result(result, success=success, raw=raw)
        except Exception as e:
            await self._show_result(str(e), success=False, raw=True)

    def _delete_selected_site(self, params: dict):
        module = self.current_module

        async def confirmed(accepted: bool) -> None:
            if not accepted:
                return
            try:
                result = module.execute_action("site_delete", params)
            except (OSError, RuntimeError, ValueError) as error:
                await self._show_result(str(error), success=False, raw=True)
            else:
                await self._show_result(result, raw=True)

        return confirmed

    async def _show_package_results(self, options: list[tuple[str, str]] | None) -> None:
        if options is None:
            return
        if options:
            await self._show_form("install", package_options=options)
        else:
            self.notify("No se encontraron paquetes.")

    async def _show_result(self, result: str, success: bool = True, *, raw: bool = False) -> None:
        """Muestra el resultado de una accion en controles GUI."""
        self.state = "result"
        content = self.query_one("#content_scroll", ScrollableContainer)
        await content.remove_children()
        title = "Acción completada" if success else "Acción con errores"
        await content.mount(Static(title, classes="content-title"))
        result = result or "Sin datos adicionales"
        rows = [] if raw else self._result_rows(result)
        if rows:
            table = DataTable(id="result_table")
            table.cursor_type = "row"
            columns = self._normalize_columns(rows)
            table.add_columns(*columns)
            for row in rows:
                table.add_row(*(row.get(column, "") for column in columns))
            await content.mount(table)
        else:
            message = result if raw else self._friendly_result_message(result, success)
            await content.mount(Static(message, classes="status-panel", markup=not raw))
        back_btn = Button("Volver", id="btn_back")
        await content.mount(back_btn)

    def _normalize_columns(self, rows: List[Dict[str, str]]) -> List[str]:
        columns: List[str] = []
        for row in rows:
            for column in row.keys():
                if column not in columns:
                    columns.append(column)
        return columns[:8] or ["Resultado"]

    def _result_rows(self, text: str) -> List[Dict[str, str]]:
        clean_lines = [line.strip() for line in text.splitlines() if line.strip()]
        if not clean_lines:
            return []
        systemctl_rows = self._systemctl_status_rows(clean_lines)
        if systemctl_rows:
            return systemctl_rows
        if clean_lines[0].lower().startswith(("error:", "traceback")):
            return []
        if len(clean_lines) == 1 and not self._looks_tabular(clean_lines[0]):
            return []

        rows: List[Dict[str, str]] = []
        if all(":" in line and not line.lower().startswith(("error:", "traceback")) for line in clean_lines):
            for line in clean_lines:
                key, value = line.split(":", 1)
                rows.append({"Campo": key.strip(), "Valor": value.strip() or "-"})
            return rows

        header = self._split_columns(clean_lines[0])
        has_header = len(header) > 1 and any(not part.isdigit() for part in header)
        data_lines = clean_lines[1:] if has_header else clean_lines
        columns = header if has_header else ["Linea", "Detalle"]
        for index, line in enumerate(data_lines, start=1):
            parts = self._split_columns(line)
            if len(columns) == 2 and columns == ["Linea", "Detalle"]:
                rows.append({"Linea": str(index), "Detalle": line[:180]})
                continue
            row = {column: parts[pos] if pos < len(parts) else "" for pos, column in enumerate(columns)}
            if row:
                rows.append(row)
        return rows[:200]

    def _systemctl_status_rows(self, lines: List[str]) -> List[Dict[str, str]]:
        if not any(
            label in line.lower()
            for line in lines
            for label in ("loaded:", "active:", "main pid:")
        ):
            return []
        rows = []
        for label in ("Loaded", "Active", "Main PID"):
            prefix = f"{label}:"
            match = next((line for line in lines if line.lower().startswith(prefix.lower())), None)
            if match:
                rows.append({"Campo": label, "Valor": match.split(":", 1)[1].strip()})
        return rows

    def _split_columns(self, line: str) -> List[str]:
        if "\t" in line:
            return [part.strip() for part in line.split("\t") if part.strip()]
        return [part.strip() for part in re.split(r"\s{2,}", line) if part.strip()]

    def _looks_tabular(self, line: str) -> bool:
        return "\t" in line or bool(re.search(r"\s{2,}", line)) or ":" in line

    def _friendly_result_message(self, result: str, success: bool) -> str:
        lowered = result.lower()
        if lowered.startswith(("error:", "traceback")):
            return "La operación no pudo completarse. Revisa permisos, parámetros o disponibilidad del servicio."
        if success and lowered in {"ok", "success"}:
            return "La operación finalizó correctamente."
        if success and len(result) < 120 and not any(token in lowered for token in ["●", "loaded:", "active:", "journal", "systemctl"]):
            return result
        if not success:
            return "La operación no pudo completarse. Revisa permisos, parámetros o disponibilidad del servicio."
        return "La operación finalizó. El resultado fue resumido para mantener la vista en formato GUI."

    async def _go_back(self) -> None:
        """Navega hacia atrás segun el estado actual."""
        if self.state == "dashboard":
            self.state = "modules"
            self.query_one("#module_list", ListView).focus()
        elif self.state in {"form", "image_catalog"}:
            self.state = "dashboard"
            await self._populate_module_dashboard()
        elif self.state == "result":
            self.state = "dashboard"
            await self._populate_module_dashboard()
        # En state == "modules" no hacer nada

    async def action_go_back(self) -> None:
        await self._go_back()

    async def action_quit(self) -> None:
        if self.image_pull_active:
            self.quit_after_image_pull = True
            self.notify("La aplicación se cerrará cuando Docker termine la descarga.")
            return
        await super().action_quit()

    def action_show_help(self) -> None:
        self.notify("Ayuda no implementada aun", severity="information")

    async def action_execute_action(self) -> None:
        if self.state == "form":
            await self._execute_current_action()

    async def on_list_view_selected(self, event: ListView.Selected) -> None:
        if event.list_view.id == "module_list":
            if not event.item:
                return
            index = event.list_view.index
            if index is None:
                return
            mod_names = list(self.registry.get_all().keys())
            await self._show_module_by_index(index)

    async def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "btn_execute":
            await self._execute_current_action()
        elif event.button.id == "btn_back":
            await self._go_back()
        elif event.button.id and event.button.id.startswith("pick_"):
            name = event.button.id.removeprefix("pick_")
            field = self.query_one(f"#input_{name}", Input)

            def apply_path(path: str | None) -> None:
                if path is not None and field.is_attached:
                    field.value = path
                    field.focus()

            self.push_screen(PathPicker(directory=name in {"mountpoint", "raiz"}), apply_path)
        elif event.button.id == "btn_refresh_image_catalog":
            self._load_image_catalog(refresh=True)
        elif event.button.id == "btn_pull_image":
            if self.image_pull_active:
                return
            catalog = self.query_one("#image_catalog", Select)
            if catalog.is_blank():
                self.notify("Selecciona una imagen del catálogo.", severity="warning")
                return
            tag = self.query_one("#image_tag", Input).value.strip() or "latest"
            self.image_pull_active = True
            self.query_one("#image_pull_status", Vertical).display = True
            self.query_one("#image_pull_label", Static).update(f"Descargando {catalog.value}:{tag}")
            bar = self.query_one("#image_pull_progress", ProgressBar)
            bar.display = True
            bar.update(total=None, progress=0)
            self._run_container_image_action(
                "pull_image", {"imagen": catalog.value, "etiqueta": tag}, event.button,
            )
        elif event.button.id == "btn_service_detail":
            await self._show_selected_service_detail()
        elif event.button.id and event.button.id.startswith("web_"):
            await self._execute_web_service_control(event.button.id.removeprefix("web_"))
        elif event.button.id == "btn_process_refresh":
            await self._refresh_process_table()
        elif event.button.id == "btn_process_kill":
            await self._terminate_selected_process()
        elif event.button.id and event.button.id.startswith("sort_"):
            await self._sort_process_table(event.button.id.removeprefix("sort_"), descending=True)
        elif event.button.id and event.button.id.startswith("action_"):
            action_name = event.button.id.replace("action_", "", 1)
            if self.current_module and action_name in self.current_module.actions:
                if self.current_module.name == "web_services":
                    self.selected_service = self._web_service_at_cursor()
                if self.current_module.name == "containers" and action_name == "pull_image":
                    await self._show_image_catalog()
                    return
                params_spec = self.current_module.actions[action_name].get("params", {})
                self.current_action = action_name
                if params_spec:
                    self.state = "form"
                    await self._show_form(action_name)
                else:
                    self.action_inputs = {}
                    await self._execute_current_action()

    async def on_data_table_row_selected(self, event: DataTable.RowSelected) -> None:
        if event.data_table.id == "services_table" and event.row_key is not None:
            value = event.row_key.value
            if value != "Sin servicios activos detectados":
                self.selected_service = str(value)
        elif event.data_table.id == "process_table" and event.row_key is not None:
            value = event.row_key.value
            if str(value).isdigit():
                self.selected_process_pid = int(str(value))
        elif event.data_table.id == "container_images_table":
            repository, tag, image_id, _ = event.data_table.get_row(event.row_key)
            image = f"{repository}:{tag}" if "<none>" not in (repository, tag) else image_id
            self.state = "form"
            await self._show_form("run_image", image=image)

    async def _terminate_selected_process(self) -> None:
        if not self.current_module or self.current_module.name != "performance":
            return
        try:
            table = self.query_one("#process_table", DataTable)
            if table.cursor_row is not None and table.cursor_row < len(table.rows):
                key = list(table.rows.keys())[table.cursor_row]
                value = str(key.value)
                if value.isdigit():
                    self.selected_process_pid = int(value)
        except Exception:
            pass
        if not self.selected_process_pid:
            self.notify("Selecciona un proceso en la tabla", severity="warning")
            return
        result = self.current_module.execute_action("terminate_process", {"pid": self.selected_process_pid})
        if result and result.lower().startswith("error:"):
            self.notify(result, severity="error")
        else:
            self.notify(result or "Proceso terminado", severity="information")
        self.selected_process_pid = None
        await self._refresh_process_table()

    async def _show_selected_service_detail(self) -> None:
        self.state = "result"
        table = self.query_one("#services_table", DataTable)
        if table.cursor_row is not None and table.cursor_row < len(table.rows):
            key = list(table.rows.keys())[table.cursor_row]
            self.selected_service = str(key.value)
        if not self.selected_service or self.selected_service == "Sin servicios activos detectados":
            self.notify("Selecciona un servicio activo en la tabla", severity="warning")
            return
        content = self.query_one("#content_scroll", ScrollableContainer)
        await content.remove_children()
        await content.mount(Static(f"Servicio: {self.selected_service}", classes="content-title"))
        matching = [service for service in list_active_services() if service["unit"] == self.selected_service]
        table = DataTable(id="result_table")
        table.add_columns("Campo", "Valor")
        if matching:
            service = matching[0]
            labels = {
                "unit": "Servicio",
                "load": "Carga",
                "active": "Estado",
                "sub": "Subestado",
                "description": "Descripción",
            }
            for key, label in labels.items():
                table.add_row(label, service.get(key, "-") or "-")
        else:
            table.add_row("Estado", "No activo o no disponible")
        await content.mount(table)
        await content.mount(Button("Volver", id="btn_back"))
